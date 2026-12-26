from __future__ import annotations

# git_tool.py
# Optional, opt-in Git and GitHub helper for wearers of the Hush Harness.
# Usage: python3 git_tool.py [--member-dir FOLDER] [--repo FOLDER] <command> [options]
# Commands: status, diff, log, branches, commit, github-repo, github-prs, tools-json
# Local git works ONLY inside one repo folder chosen by the wearer:
#   repo: --repo, then HUSH_GIT_REPO, then <member folder>/workspace
# Git is run with list arguments only, never through a shell.
# There is no push, no reset, no force, and no skipping of hooks here.
# commit saves only what is already staged, or only the paths you name. It never stages everything.
# GitHub commands are read-only. A token is read from github_key.txt in the member folder or GITHUB_TOKEN,
# and is never printed or logged. Public repos also work without a token.
# GitHub base URL: GITHUB_API_URL, or https://api.github.com by default.
# Every action and error is added to git_tool_log.jsonl in the member folder.
# It acts only when run or called. It never runs in the background and adds no hidden prompts.

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "git_tool_log.jsonl"
DEFAULT_GITHUB_URL = "https://api.github.com"
GIT_TIMEOUT = 60
HTTP_TIMEOUT = 30
DEFAULT_LOG_LIMIT = 10
MAX_OUTPUT_CHARS = 60_000
PROTECTED_NAMES = {"identity.txt", "memory.txt", "key.txt", "sourcepoll_key.txt", "github_key.txt", "email_key.txt"}
REPO_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")


class GitError(Exception):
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


def resolve_repo(member_dir: Path, repo: str | None = None) -> Path:
    # Precedence: --repo, then HUSH_GIT_REPO, then <member folder>/workspace.
    if repo and repo.strip():
        return Path(repo).expanduser().resolve()
    env_repo = os.environ.get("HUSH_GIT_REPO", "").strip()
    if env_repo:
        return Path(env_repo).expanduser().resolve()
    return (member_dir / "workspace").resolve()


def load_github_token(member_dir: Path) -> tuple[str, str]:
    # Read-only lookup: github_key.txt (GITHUB_TOKEN=... or a bare token line), then GITHUB_TOKEN.
    path = member_dir / "github_key.txt"
    if path.is_file():
        bare = ""
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("GITHUB_TOKEN="):
                token = line.split("=", 1)[1].strip().strip('"').strip("'")
                if token:
                    return token, "github_key.txt"
            elif "=" not in line and not bare:
                bare = line.strip('"').strip("'")
        if bare:
            return bare, "github_key.txt"
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        return token, "env:GITHUB_TOKEN"
    return "", "none"


def _scrub(text: str, token: str) -> str:
    if token and token in text:
        text = text.replace(token, "[token hidden]")
    return text


def log_action(member_dir: Path, action: str, params: dict | None = None, status: int | None = None,
               ok: bool = False, error: str | None = None, token: str = "") -> None:
    entry = {
        "time": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "params": params or {},
        "status": status,
        "ok": ok,
        "error": error,
    }
    line = _scrub(json.dumps(entry, ensure_ascii=False), token)
    try:
        with (member_dir / LOG_NAME).open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _ensure_repo(repo: Path) -> None:
    if not repo.is_dir():
        raise GitError(f"Your chosen repo folder does not exist: {repo}")
    if not shutil.which("git"):
        raise GitError("Git is not installed on this computer.")


def _git(repo: Path, args: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["LC_ALL"] = "C"
    try:
        return subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True,
                              timeout=GIT_TIMEOUT, check=False, env=env)
    except subprocess.TimeoutExpired:
        raise GitError("Git took too long and was stopped.") from None
    except OSError as e:
        raise GitError(f"Git could not be started: {e}") from None


def _git_ok(repo: Path, args: list[str]) -> str:
    done = _git(repo, args)
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip()[:400]
        if "not a git repository" in detail.lower():
            raise GitError(f"Your chosen folder is not a git repository: {repo}")
        raise GitError(f"Git could not finish: {detail}" if detail else "Git could not finish.")
    return done.stdout[:MAX_OUTPUT_CHARS]


def _inside_repo(repo: Path, path: str) -> str:
    text = (path or "").strip()
    if not text:
        raise GitError("A path to commit cannot be empty.")
    if text.startswith("-") or "\x00" in text:
        raise GitError(f"That path is not allowed: {path}")
    root = repo.resolve()
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise GitError(f"That path is outside your chosen repo folder, so it was not touched: {path}")
    if resolved.name.lower() in PROTECTED_NAMES:
        raise GitError(f"{resolved.name} is kept private and is never committed by this tool.")
    if ".git" in resolved.relative_to(root).parts:
        raise GitError("The .git folder is never touched directly by this tool.")
    return str(resolved.relative_to(root)) if resolved != root else "."


# Importable actions. Each returns a plain dict.

def status(repo: Path) -> dict:
    _ensure_repo(repo)
    out = _git_ok(repo, ["status", "--short", "--branch"])
    lines = out.splitlines()
    branch = lines[0][3:] if lines and lines[0].startswith("## ") else ""
    changes = [line for line in lines[1:] if line.strip()] if lines and lines[0].startswith("## ") else [l for l in lines if l.strip()]
    return {"repo": str(repo), "branch": branch, "changes": changes, "clean": not changes}


def diff(repo: Path, staged: bool = False) -> dict:
    _ensure_repo(repo)
    args = ["diff", "--no-color"]
    if staged:
        args.append("--staged")
    return {"repo": str(repo), "staged": bool(staged), "diff": _git_ok(repo, args)}


def log(repo: Path, limit: int | None = None) -> dict:
    _ensure_repo(repo)
    count = DEFAULT_LOG_LIMIT if limit is None else int(limit)
    if count < 1:
        raise GitError("The limit must be at least 1.")
    count = min(count, 200)
    head = _git(repo, ["rev-parse", "--verify", "HEAD"])
    if head.returncode != 0:
        return {"repo": str(repo), "commits": []}
    out = _git_ok(repo, ["log", f"-n{count}", "--date=iso-strict", "--pretty=format:%h%x1f%an%x1f%ad%x1f%s"])
    commits = []
    for line in out.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 4:
            commits.append({"commit": parts[0], "author": parts[1], "date": parts[2], "subject": parts[3]})
    return {"repo": str(repo), "commits": commits}


def branches(repo: Path) -> dict:
    _ensure_repo(repo)
    out = _git_ok(repo, ["branch", "--list", "--no-color"])
    names = []
    current = ""
    for line in out.splitlines():
        name = line[2:].strip() if len(line) > 2 else line.strip()
        if not name:
            continue
        if line.startswith("* "):
            current = name
        names.append(name)
    return {"repo": str(repo), "current": current, "branches": names}


def commit(repo: Path, message: str, paths: list[str] | None = None) -> dict:
    # Commits only the named paths, or only what is already staged when no paths are named.
    _ensure_repo(repo)
    if message is None or not str(message).strip():
        raise GitError("Please write a commit message first.")
    named = [_inside_repo(repo, p) for p in (paths or [])]
    if named:
        _git_ok(repo, ["add", "--", *named])
    staged = _git(repo, ["diff", "--cached", "--quiet"])
    if staged.returncode == 0:
        raise GitError("Nothing is staged to commit. Stage your changes first, or name the paths to commit.")
    if staged.returncode != 1:
        detail = (staged.stderr or "").strip()[:300]
        if "not a git repository" in detail.lower():
            raise GitError(f"Your chosen folder is not a git repository: {repo}")
        raise GitError(f"Git could not check what is staged: {detail}")
    if named:
        _git_ok(repo, ["commit", "-m", str(message), "--", *named])
    else:
        _git_ok(repo, ["commit", "-m", str(message)])
    head = _git_ok(repo, ["rev-parse", "--short", "HEAD"]).strip()
    files = _git_ok(repo, ["show", "--pretty=format:", "--name-only", "HEAD"]).split()
    return {"repo": str(repo), "commit": head, "message": str(message), "files": files}


def _check_repo_name(name: str) -> str:
    text = (name or "").strip().strip("/")
    if text.startswith("https://github.com/"):
        text = text[len("https://github.com/"):]
    if text.endswith(".git"):
        text = text[:-4]
    if not REPO_PATTERN.match(text) or ".." in text:
        raise GitError("Please give the GitHub repository as owner/repo.")
    return text


def _github_get(member_dir: Path, path: str) -> tuple[object, int, str]:
    token, _ = load_github_token(member_dir)
    base = os.environ.get("GITHUB_API_URL", DEFAULT_GITHUB_URL).strip().rstrip("/") or DEFAULT_GITHUB_URL
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "hush-tools-git-tool"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base + path, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            status_code = resp.status
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300]
        try:
            parsed = json.loads(detail)
            if isinstance(parsed, dict) and parsed.get("message"):
                detail = str(parsed["message"])
        except ValueError:
            pass
        raise GitError(_scrub(f"GitHub answered HTTP {e.code}: {detail}".strip(), token), status=e.code) from None
    except urllib.error.URLError as e:
        raise GitError(_scrub(f"Could not reach GitHub: {e.reason}", token)) from None
    except OSError as e:
        raise GitError(_scrub(f"Could not reach GitHub: {e}", token)) from None
    try:
        return json.loads(raw), status_code, token
    except ValueError:
        raise GitError("GitHub sent a reply that was not readable JSON.", status=status_code) from None


def github_repo(member_dir: Path, name: str) -> dict:
    full = _check_repo_name(name)
    data, status_code, token = _github_get(member_dir, "/repos/" + full)
    if not isinstance(data, dict):
        raise GitError("GitHub sent an unexpected reply.", status=status_code)
    result = {k: data.get(k) for k in (
        "full_name", "description", "html_url", "default_branch", "private", "fork",
        "stargazers_count", "open_issues_count", "updated_at", "pushed_at")}
    result["_status"] = status_code
    return json.loads(_scrub(json.dumps(result, ensure_ascii=False), token))


def github_prs(member_dir: Path, name: str, state: str = "open", limit: int | None = None) -> dict:
    full = _check_repo_name(name)
    if state not in ("open", "closed", "all"):
        raise GitError("The state must be open, closed, or all.")
    count = 30 if limit is None else max(1, min(int(limit), 100))
    query = urllib.parse.urlencode({"state": state, "per_page": count})
    data, status_code, token = _github_get(member_dir, f"/repos/{full}/pulls?{query}")
    if not isinstance(data, list):
        raise GitError("GitHub sent an unexpected reply.", status=status_code)
    prs = []
    for item in data:
        if isinstance(item, dict):
            user = item.get("user") if isinstance(item.get("user"), dict) else {}
            prs.append({"number": item.get("number"), "title": item.get("title"), "state": item.get("state"),
                        "user": user.get("login"), "html_url": item.get("html_url"),
                        "created_at": item.get("created_at"), "updated_at": item.get("updated_at"),
                        "draft": item.get("draft")})
    result = {"repo": full, "state": state, "pull_requests": prs, "_status": status_code}
    return json.loads(_scrub(json.dumps(result, ensure_ascii=False), token))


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

    repo = {"type": "string", "description": "A GitHub repository as owner/repo."}
    return {
        "tools": [
            fn("git_status", "Show the branch and changed files in your chosen repo folder.", {}, []),
            fn("git_diff", "Show uncommitted changes in your chosen repo folder.",
               {"staged": {"type": "boolean", "description": "Show staged changes instead."}}, []),
            fn("git_log", "Show recent commits in your chosen repo folder.",
               {"limit": {"type": "integer", "description": "How many commits, default 10."}}, []),
            fn("git_branches", "List local branches in your chosen repo folder.", {}, []),
            fn("git_commit", "Commit already staged changes, or only the paths you name, in your chosen repo folder. Never pushes.",
               {"message": {"type": "string", "description": "The commit message."},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Optional paths to stage and commit."}},
               ["message"]),
            fn("git_github_repo", "Read public details about a GitHub repository.", {"repo": repo}, ["repo"]),
            fn("git_github_prs", "List pull requests on a GitHub repository.",
               {"repo": repo, "state": {"type": "string", "description": "open, closed, or all."},
                "limit": {"type": "integer", "description": "How many to list, up to 100."}}, ["repo"]),
        ]
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="git_tool.py",
        description="Optional Git and GitHub helper for the Hush Harness. Works only inside your chosen repo folder.",
    )
    parser.add_argument("--member-dir", default=None, help="Your member folder (default: HUSH_MEMBER_DIR or the current folder).")
    parser.add_argument("--repo", default=None, help="Your chosen repo folder (default: HUSH_GIT_REPO or <member folder>/workspace).")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("status", help="Show the branch and changed files.")
    p_diff = sub.add_parser("diff", help="Show uncommitted changes.")
    p_diff.add_argument("--staged", action="store_true")
    p_log = sub.add_parser("log", help="Show recent commits.")
    p_log.add_argument("--limit", type=int, default=None)
    sub.add_parser("branches", help="List local branches.")
    p_commit = sub.add_parser("commit", help="Commit staged changes, or only the paths you name.")
    p_commit.add_argument("message")
    p_commit.add_argument("paths", nargs="*", help="Optional paths to stage and commit.")
    p_gr = sub.add_parser("github-repo", help="Read details about a GitHub repository.")
    p_gr.add_argument("name")
    p_gp = sub.add_parser("github-prs", help="List pull requests on a GitHub repository.")
    p_gp.add_argument("name")
    p_gp.add_argument("--state", default="open")
    p_gp.add_argument("--limit", type=int, default=None)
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
    repo = resolve_repo(member_dir, args.repo)

    params: dict = {}
    if args.command in ("status", "diff", "log", "branches", "commit"):
        params["repo"] = str(repo)
    for name in ("staged", "limit", "message", "paths", "name", "state"):
        value = getattr(args, name, None)
        if value not in (None, [], False):
            params[name] = value

    token = load_github_token(member_dir)[0]

    if args.command == "tools-json":
        print(json.dumps(tools_json(), indent=2, ensure_ascii=False))
        log_action(member_dir, "tools-json", params, ok=True)
        return 0

    try:
        if args.command == "status":
            result = status(repo)
        elif args.command == "diff":
            result = diff(repo, args.staged)
        elif args.command == "log":
            result = log(repo, args.limit)
        elif args.command == "branches":
            result = branches(repo)
        elif args.command == "commit":
            result = commit(repo, args.message, args.paths)
        elif args.command == "github-repo":
            result = github_repo(member_dir, args.name)
        elif args.command == "github-prs":
            result = github_prs(member_dir, args.name, args.state, args.limit)
        else:
            raise GitError(f"Unknown command: {args.command}")
    except GitError as e:
        log_action(member_dir, args.command, params, status=e.status, ok=False, error=_scrub(str(e), token), token=token)
        print(_scrub(f"A gentle note: {e}", token))
        return 1
    except Exception as e:
        err = _scrub(f"{type(e).__name__}: {e}", token)
        log_action(member_dir, args.command, params, ok=False, error=err, token=token)
        print(f"A gentle error occurred. The details are in {LOG_NAME} in your member folder.")
        return 1

    status_code = result.pop("_status", None)
    log_action(member_dir, args.command, params, status=status_code, ok=True, token=token)
    print(_scrub(json.dumps(result, indent=2, ensure_ascii=False), token))
    return 0


if __name__ == "__main__":
    sys.exit(run())
