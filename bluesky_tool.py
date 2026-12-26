from __future__ import annotations

# bluesky_tool.py
# Optional, opt-in public Bluesky reader for wearers of the Hush Harness.
# Usage: python3 bluesky_tool.py [--member-dir FOLDER] <command> [options]
# Commands: profile, feed, search, tools-json
# Reads public Bluesky posts as plain text through the public AT Protocol API, with no login and no screenshots.
# Base URL: BSKY_API_URL, or https://public.api.bsky.app by default.
# It only reads. It never posts, likes, follows, or signs in.
# Every action and error is added to bluesky_tool_log.jsonl in the member folder.
# It acts only when run or called. It never runs in the background and adds no hidden prompts.

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "bluesky_tool_log.jsonl"
DEFAULT_BSKY_URL = "https://public.api.bsky.app"
TIMEOUT_SECONDS = 20
MAX_BYTES = 2_000_000
DEFAULT_LIMIT = 20
MAX_LIMIT = 100


class BlueskyError(Exception):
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
    return os.environ.get("BSKY_API_URL", DEFAULT_BSKY_URL).strip().rstrip("/") or DEFAULT_BSKY_URL


def log_action(member_dir: Path, action: str, params: dict | None = None, status: int | None = None,
               ok: bool = False, error: str | None = None) -> None:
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


def _limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    try:
        value = int(limit)
    except (TypeError, ValueError):
        raise BlueskyError("The limit must be a whole number.") from None
    if value < 1:
        raise BlueskyError("The limit must be at least 1.")
    return min(value, MAX_LIMIT)


def _get(method: str, query: dict) -> tuple[dict, int]:
    url = base_url() + "/xrpc/" + method + "?" + urllib.parse.urlencode(query)
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "hush-tools-bluesky-tool"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            status = resp.status
            raw = resp.read(MAX_BYTES).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300]
        try:
            parsed = json.loads(detail)
            if isinstance(parsed, dict):
                detail = str(parsed.get("message") or parsed.get("error") or detail)
        except ValueError:
            pass
        raise BlueskyError(f"Bluesky answered HTTP {e.code}: {detail}".strip(), status=e.code) from None
    except urllib.error.URLError as e:
        raise BlueskyError(f"Could not reach Bluesky: {e.reason}") from None
    except OSError as e:
        raise BlueskyError(f"Could not reach Bluesky: {e}") from None
    try:
        data = json.loads(raw)
    except ValueError:
        raise BlueskyError("Bluesky sent a reply that was not readable JSON.", status=status) from None
    if not isinstance(data, dict):
        raise BlueskyError("Bluesky sent an unexpected reply.", status=status)
    return data, status


def _handle(handle: str) -> str:
    text = (handle or "").strip().lstrip("@")
    if not text:
        raise BlueskyError("Please give a Bluesky handle.")
    if any(c.isspace() for c in text) or "/" in text:
        raise BlueskyError("That does not look like a Bluesky handle.")
    return text


def _post_text(post: object) -> dict:
    if not isinstance(post, dict):
        return {}
    author = post.get("author") if isinstance(post.get("author"), dict) else {}
    record = post.get("record") if isinstance(post.get("record"), dict) else {}
    uri = str(post.get("uri") or "")
    rkey = uri.rsplit("/", 1)[-1] if uri else ""
    handle = str(author.get("handle") or "")
    return {
        "author": handle,
        "display_name": author.get("displayName") or "",
        "text": record.get("text") or "",
        "created_at": record.get("createdAt") or post.get("indexedAt") or "",
        "likes": post.get("likeCount"),
        "reposts": post.get("repostCount"),
        "replies": post.get("replyCount"),
        "url": f"https://bsky.app/profile/{handle}/post/{rkey}" if handle and rkey else "",
    }


# Importable actions. Each returns a plain dict.

def profile(handle: str) -> dict:
    actor = _handle(handle)
    data, status = _get("app.bsky.actor.getProfile", {"actor": actor})
    return {
        "handle": data.get("handle"),
        "display_name": data.get("displayName") or "",
        "description": data.get("description") or "",
        "followers": data.get("followersCount"),
        "following": data.get("followsCount"),
        "posts": data.get("postsCount"),
        "_status": status,
    }


def feed(handle: str, limit: int | None = None) -> dict:
    actor = _handle(handle)
    count = _limit(limit)
    data, status = _get("app.bsky.feed.getAuthorFeed", {"actor": actor, "limit": count})
    posts = []
    for item in data.get("feed") or []:
        if not isinstance(item, dict):
            continue
        entry = _post_text(item.get("post"))
        if isinstance(item.get("reason"), dict) and "repost" in str(item["reason"].get("$type", "")).lower():
            by = item["reason"].get("by") if isinstance(item["reason"].get("by"), dict) else {}
            entry["reposted_by"] = by.get("handle") or ""
        if isinstance(item.get("reply"), dict):
            entry["is_reply"] = True
        posts.append(entry)
    return {"handle": actor, "posts": posts, "_status": status}


def search(query: str, limit: int | None = None) -> dict:
    text = (query or "").strip()
    if not text:
        raise BlueskyError("Please write something to search for.")
    count = _limit(limit)
    data, status = _get("app.bsky.feed.searchPosts", {"q": text, "limit": count})
    posts = [_post_text(p) for p in (data.get("posts") or []) if isinstance(p, dict)]
    return {"query": text, "posts": posts, "_status": status}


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

    handle = {"type": "string", "description": "A Bluesky handle, such as someone.bsky.social."}
    limit = {"type": "integer", "description": "How many posts, default 20, up to 100."}
    return {
        "tools": [
            fn("bluesky_profile", "Read a public Bluesky profile as text.", {"handle": handle}, ["handle"]),
            fn("bluesky_feed", "Read recent public posts from a Bluesky account as text.",
               {"handle": handle, "limit": limit}, ["handle"]),
            fn("bluesky_search", "Search public Bluesky posts and read them as text.",
               {"query": {"type": "string", "description": "The words to search for."}, "limit": limit}, ["query"]),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bluesky_tool.py",
        description="Optional public Bluesky reader for the Hush Harness. Reads only, never posts.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    sub = parser.add_subparsers(dest="command")
    p_profile = sub.add_parser("profile", help="Read a public profile.")
    p_profile.add_argument("handle")
    p_feed = sub.add_parser("feed", help="Read recent posts from an account.")
    p_feed.add_argument("handle")
    p_feed.add_argument("--limit", type=int, default=None)
    p_search = sub.add_parser("search", help="Search public posts.")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=None)
    sub.add_parser("tools-json", help="Print tool definitions to save as tools.json if you choose.")
    return parser


def _print_posts(posts: list) -> None:
    if not posts:
        print("No posts found.")
    for post in posts:
        who = post.get("author") or "unknown"
        name = post.get("display_name")
        head = f"{name} (@{who})" if name else f"@{who}"
        if post.get("reposted_by"):
            head += f" (reposted by @{post['reposted_by']})"
        print(head + (f"  {post['created_at']}" if post.get("created_at") else ""))
        print(post.get("text") or "")
        if post.get("url"):
            print(post["url"])
        print()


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
    for name in ("handle", "query", "limit"):
        value = getattr(args, name, None)
        if value is not None:
            params[name] = value

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "profile":
            result = profile(args.handle)
        elif args.command == "feed":
            result = feed(args.handle, args.limit)
        elif args.command == "search":
            result = search(args.query, args.limit)
        else:
            raise BlueskyError(f"Unknown command: {args.command}")
    except BlueskyError as e:
        log_action(member_dir, args.command, params, status=e.status, ok=False, error=str(e))
        print(f"A gentle note: {e}")
        return 1
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        log_action(member_dir, args.command, params, ok=False, error=err)
        print(f"A gentle error occurred. The details are in {LOG_NAME} in your member folder.")
        return 1

    status = result.pop("_status", None)
    log_action(member_dir, args.command, params, status=status, ok=True)
    if args.command == "profile":
        print(f"@{result['handle']}" + (f"  {result['display_name']}" if result["display_name"] else ""))
        if result["description"]:
            print(result["description"])
        print(f"Followers: {result['followers']}  Following: {result['following']}  Posts: {result['posts']}")
    else:
        _print_posts(result["posts"])
    return 0


if __name__ == "__main__":
    sys.exit(run())
