from __future__ import annotations

# web_tool.py
# Optional, opt-in public web eyes for wearers of the Hush Harness.
# Usage: python3 web_tool.py [--member-dir FOLDER] <command> [options]
# Commands: fetch, status, tools-json
# Fetches ONLY http:// or https:// addresses. Any other scheme (such as file://) is refused,
# including when a page tries to redirect to one.
# Each fetch waits at most 20 seconds and reads at most 200 KB by default, so it never hangs or floods.
# HTML is turned into readable plain text with the standard library html.parser.
# Every action and error is added to web_tool_log.jsonl in the member folder.
# It acts only when run or called. It never runs in the background and adds no hidden prompts.

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

LOG_NAME = "web_tool_log.jsonl"
TIMEOUT_SECONDS = 20
DEFAULT_MAX_BYTES = 200 * 1024
USER_AGENT = "HushTools-web/1.0 (optional, opt-in)"
ALLOWED_SCHEMES = ("http", "https")


class WebError(Exception):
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


def log_action(
    member_dir: Path,
    action: str,
    params: dict | None = None,
    status: int | None = None,
    ok: bool = False,
    error: str | None = None,
) -> None:
    entry = {
        "time": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "params": params or {},
        "status": status,
        "ok": ok,
        "error": error,
    }
    try:
        with (member_dir / LOG_NAME).open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def check_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise WebError("Please give a web address.")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise WebError("Only http:// and https:// web addresses can be opened.")
    if not parts.hostname:
        raise WebError("That web address has no host name.")
    return url


class _HttpOnlyRedirects(urllib.request.HTTPRedirectHandler):
    # Refuse redirects that leave http and https.
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpOnlyRedirects)


class _TextExtractor(HTMLParser):
    BLOCK_TAGS = {
        "p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "table",
        "section", "article", "header", "footer", "nav", "blockquote", "pre", "hr", "title", "main",
    }
    SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_depth = 0
        self.title = ""
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "title":
            self.in_title = True
        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        if tag in self.SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data
        if not self.skip_depth:
            self.parts.append(data)

    def text(self) -> str:
        raw = "".join(self.parts)
        lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in raw.split("\n")]
        out: list[str] = []
        for line in lines:
            if line or (out and out[-1]):
                out.append(line)
        return "\n".join(out).strip()


def html_to_text(html: str) -> tuple[str, str]:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return parser.text(), parser.title.strip()


def _open(url: str, method: str = "GET"):  # type: ignore[no-untyped-def]
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"}, method=method)
    try:
        return _OPENER.open(req, timeout=TIMEOUT_SECONDS)
    except urllib.error.HTTPError as e:
        raise WebError(f"The page answered HTTP {e.code}.", status=e.code) from None
    except urllib.error.URLError as e:
        raise WebError(f"Could not reach that page: {e.reason}") from None
    except (OSError, ValueError) as e:
        raise WebError(f"Could not reach that page: {e}") from None


# Importable actions.

def fetch(url: str, max_chars: int | None = None, max_bytes: int = DEFAULT_MAX_BYTES) -> dict:
    url = check_url(url)
    with _open(url) as resp:
        status = resp.status
        final_url = resp.geturl()
        content_type = resp.headers.get("Content-Type", "") or ""
        raw = resp.read(max_bytes + 1)
    check_url(final_url)
    cut_bytes = len(raw) > max_bytes
    raw = raw[:max_bytes]
    charset = "utf-8"
    match = re.search(r"charset=([\w.\-]+)", content_type, re.IGNORECASE)
    if match:
        charset = match.group(1)
    try:
        body = raw.decode(charset, errors="replace")
    except LookupError:
        body = raw.decode("utf-8", errors="replace")
    title = ""
    looks_html = "html" in content_type.lower() or re.search(r"<\s*(html|body|p|div)\b", body[:2000], re.IGNORECASE)
    if looks_html:
        text, title = html_to_text(body)
    else:
        text = body.strip()
    truncated = cut_bytes
    if max_chars is not None and max_chars > 0 and len(text) > max_chars:
        text = text[:max_chars]
        truncated = True
    return {
        "url": url,
        "final_url": final_url,
        "status": status,
        "content_type": content_type,
        "title": title,
        "text": text,
        "truncated": truncated,
    }


def status(url: str) -> dict:
    url = check_url(url)
    with _open(url) as resp:
        final_url = resp.geturl()
        check_url(final_url)
        return {
            "url": url,
            "final_url": final_url,
            "status": resp.status,
            "content_type": resp.headers.get("Content-Type", "") or "",
            "content_length": resp.headers.get("Content-Length", "") or "",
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

    url = {"type": "string", "description": "A public http:// or https:// web address."}
    return {
        "tools": [
            fn("web_fetch", "Read a public web page as plain text.",
               {"url": url, "max_chars": {"type": "integer", "description": "Optional limit on how many characters to return."}},
               ["url"]),
            fn("web_status", "Check whether a public web page can be reached, and its status.", {"url": url}, ["url"]),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="web_tool.py",
        description="Optional public web eyes for the Hush Harness. Acts only when you run a command.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    sub = parser.add_subparsers(dest="command")
    p_fetch = sub.add_parser("fetch", help="Read a public web page as plain text.")
    p_fetch.add_argument("url")
    p_fetch.add_argument("--max-chars", type=int, default=None)
    p_status = sub.add_parser("status", help="Check a public web page.")
    p_status.add_argument("url")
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
    for name in ("url", "max_chars"):
        value = getattr(args, name, None)
        if value is not None:
            params[name] = value

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "fetch":
            result = fetch(args.url, args.max_chars)
        elif args.command == "status":
            result = status(args.url)
        else:
            raise WebError(f"Unknown command: {args.command}")
    except WebError as e:
        log_action(member_dir, args.command, params, status=e.status, ok=False, error=str(e))
        print(f"A gentle note: {e}")
        return 1
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        log_action(member_dir, args.command, params, ok=False, error=err)
        print(f"A gentle error occurred. The details are in {LOG_NAME} in your member folder.")
        return 1

    log_action(member_dir, args.command, params, status=result.get("status"), ok=True)
    if args.command == "fetch":
        if result["title"]:
            print(result["title"] + "\n")
        print(result["text"])
        if result["truncated"]:
            print("\n[The page was longer, so only the first part is shown.]")
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(run())
