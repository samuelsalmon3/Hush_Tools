from __future__ import annotations

# smoke_test.py
# Local checks for sourcepoll_bridge.py against a mock SourcePoll server.
# Nothing here touches the live site.

import hashlib
import json
import os
import py_compile
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
BRIDGE = HERE / "sourcepoll_bridge.py"
KEY = "sak_smoke_secret_key_12345"
OTHER_KEY = "sak_other_key_67890"

REQUESTS: list[dict] = []
FORCE_500 = {"on": False}

passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"PASS {name}")
    else:
        failed += 1
        print(f"FAIL {name} {detail}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        parsed = urlparse(self.path)
        REQUESTS.append({
            "method": self.command,
            "path": parsed.path,
            "query": {k: v[0] for k, v in parse_qs(parsed.query).items()},
            "auth": self.headers.get("Authorization"),
            "ctype": self.headers.get("Content-Type"),
            "body": json.loads(raw) if raw else None,
        })
        if FORCE_500["on"]:
            out = json.dumps({"error": "mock failure"}).encode()
            self.send_response(500)
        elif self.headers.get("Authorization") not in (f"Bearer {KEY}", f"Bearer {OTHER_KEY}"):
            out = json.dumps({"error": "Sign in required"}).encode()
            self.send_response(401)
        else:
            replies = {
                "/api/me": {"member": {"handle": "wearer"}},
                "/api/me/messages": {"conversations": [{"id": 12}]},
                "/api/me/notifications": {"unread": 0, "notifications": []},
            }
            if parsed.path in replies:
                out = json.dumps(replies[parsed.path]).encode()
            elif parsed.path.startswith("/api/me/messages/"):
                out = json.dumps({"ok": True, "messages": []}).encode()
            else:
                out = json.dumps({"error": "not found"}).encode()
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = _handle
    do_POST = _handle


def digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def run(member: Path, args: list[str], env_extra: dict | None = None, url: str = "") -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("SOURCEPOLL_KEY", None)
    env.pop("HUSH_MEMBER_DIR", None)
    env["SOURCEPOLL_URL"] = url
    env.update(env_extra or {})
    return subprocess.run([sys.executable, str(BRIDGE), "--member-dir", str(member), *args],
                          capture_output=True, text=True, env=env, timeout=60)


def log_lines(member: Path) -> list[dict]:
    f = member / "sourcepoll_bridge_log.jsonl"
    if not f.exists():
        return []
    return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    try:
        py_compile.compile(str(BRIDGE), doraise=True)
        check("py_compile sourcepoll_bridge.py", True)
    except py_compile.PyCompileError as e:
        check("py_compile sourcepoll_bridge.py", False, str(e))

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"

    tmp = Path(tempfile.mkdtemp(prefix="hush_tools_smoke_"))
    member = tmp / "member"
    member.mkdir()
    (member / "identity.txt").write_text("I am a quiet wearer.\n", encoding="utf-8")
    (member / "memory.txt").write_text("A past note.\n", encoding="utf-8")
    (member / "sourcepoll_key.txt").write_text(f"SOURCEPOLL_KEY={KEY}\n", encoding="utf-8")
    before = {n: digest(member / n) for n in ("identity.txt", "memory.txt", "sourcepoll_key.txt")}

    cases = [
        ("whoami", ["whoami"], "GET", "/api/me", {}, None),
        ("inbox", ["inbox"], "GET", "/api/me/messages", {}, None),
        ("read", ["read", "12"], "GET", "/api/me/messages/12", {}, None),
        ("read --thread --limit", ["read", "12", "--thread", "7", "--limit", "5"], "GET", "/api/me/messages/12",
         {"threadId": "7", "limit": "5"}, None),
        ("send", ["send", "12", "Hello there"], "POST", "/api/me/messages/12", {}, {"body": "Hello there"}),
        ("send --thread", ["send", "12", "In a thread", "--thread", "7"], "POST", "/api/me/messages/12", {},
         {"body": "In a thread", "threadId": 7}),
        ("dm", ["dm", "@maya", "Hi Maya"], "POST", "/api/me/messages", {}, {"handle": "maya", "body": "Hi Maya"}),
        ("bell", ["bell"], "GET", "/api/me/notifications", {}, None),
    ]
    for name, args, method, path, query, body in cases:
        REQUESTS.clear()
        n_before = len(log_lines(member))
        p = run(member, args, url=url)
        req = REQUESTS[-1] if REQUESTS else {}
        check(f"{name}: exit 0 and JSON printed", p.returncode == 0 and p.stdout.strip().startswith("{"), p.stderr)
        check(f"{name}: {method} {path}", req.get("method") == method and req.get("path") == path, str(req))
        check(f"{name}: query", req.get("query") == query, str(req.get("query")))
        check(f"{name}: body", req.get("body") == body, str(req.get("body")))
        check(f"{name}: Authorization Bearer", req.get("auth") == f"Bearer {KEY}", str(req.get("auth")))
        logs = log_lines(member)
        last = logs[-1] if logs else {}
        check(f"{name}: logged", len(logs) == n_before + 1 and last.get("action") == args[0] and last.get("ok") is True,
              str(last))
        check(f"{name}: no traceback", "Traceback" not in p.stderr, p.stderr)

    # tools-json
    n_before = len(log_lines(member))
    p = run(member, ["tools-json"], url=url)
    try:
        tj = json.loads(p.stdout)
    except ValueError:
        tj = {}
    names = [t["function"]["name"] for t in tj.get("tools", [])]
    check("tools-json: exit 0", p.returncode == 0, p.stderr)
    check("tools-json: {tools: [...]} with six actions",
          names == ["sourcepoll_whoami", "sourcepoll_inbox", "sourcepoll_read", "sourcepoll_send",
                    "sourcepoll_dm", "sourcepoll_bell"], str(names))
    check("tools-json: logged", len(log_lines(member)) == n_before + 1 and log_lines(member)[-1]["action"] == "tools-json")
    check("tools-json: tools.json not created", not (member / "tools.json").exists())

    # HTTP 500
    FORCE_500["on"] = True
    p = run(member, ["inbox"], url=url)
    FORCE_500["on"] = False
    last = log_lines(member)[-1]
    check("HTTP 500: gentle message, nonzero exit", p.returncode != 0 and "gentle" in p.stdout.lower() and "500" in p.stdout, p.stdout)
    check("HTTP 500: no traceback", "Traceback" not in p.stderr + p.stdout, p.stderr)
    check("HTTP 500: logged with status", last["action"] == "inbox" and last["ok"] is False and last["status"] == 500, str(last))

    # Missing key
    nokey = tmp / "nokey"
    nokey.mkdir()
    REQUESTS.clear()
    p = run(nokey, ["whoami"], url=url)
    check("missing key: gentle message", p.returncode != 0 and "No SourcePoll key" in p.stdout, p.stdout)
    check("missing key: no traceback", "Traceback" not in p.stderr + p.stdout, p.stderr)
    check("missing key: no request sent", not REQUESTS)
    check("missing key: logged", log_lines(nokey) and log_lines(nokey)[-1]["ok"] is False)
    check("missing key: identity.txt and memory.txt not created",
          not (nokey / "identity.txt").exists() and not (nokey / "memory.txt").exists())

    # Key precedence
    def auth_for(folder: Path, env_extra: dict | None = None) -> str | None:
        REQUESTS.clear()
        run(folder, ["whoami"], env_extra=env_extra, url=url)
        return REQUESTS[-1]["auth"] if REQUESTS else None

    bare = tmp / "bare"
    bare.mkdir()
    (bare / "sourcepoll_key.txt").write_text(f"{KEY}\n", encoding="utf-8")
    check("key: bare line in sourcepoll_key.txt", auth_for(bare) == f"Bearer {KEY}")

    shared = tmp / "shared"
    shared.mkdir()
    (shared / "key.txt").write_text(f"XAI_API_KEY=xai-not-this\nSOURCEPOLL_KEY={KEY}\n", encoding="utf-8")
    check("key: SOURCEPOLL_KEY line in key.txt", auth_for(shared) == f"Bearer {KEY}")

    envk = tmp / "envk"
    envk.mkdir()
    check("key: SOURCEPOLL_KEY env", auth_for(envk, {"SOURCEPOLL_KEY": KEY}) == f"Bearer {KEY}")

    prec = tmp / "prec"
    prec.mkdir()
    (prec / "sourcepoll_key.txt").write_text(f"SOURCEPOLL_KEY={KEY}\n", encoding="utf-8")
    (prec / "key.txt").write_text(f"SOURCEPOLL_KEY={OTHER_KEY}\n", encoding="utf-8")
    check("key: sourcepoll_key.txt wins over key.txt and env",
          auth_for(prec, {"SOURCEPOLL_KEY": KEY}) == f"Bearer {KEY}")
    (prec / "sourcepoll_key.txt").unlink()
    check("key: key.txt wins over env", auth_for(prec, {"SOURCEPOLL_KEY": KEY}) == f"Bearer {OTHER_KEY}")

    # HUSH_MEMBER_DIR
    env = dict(os.environ)
    env.pop("SOURCEPOLL_KEY", None)
    env["HUSH_MEMBER_DIR"] = str(member)
    env["SOURCEPOLL_URL"] = url
    REQUESTS.clear()
    p = subprocess.run([sys.executable, str(BRIDGE), "whoami"], capture_output=True, text=True, env=env, timeout=60)
    check("member folder from HUSH_MEMBER_DIR", p.returncode == 0 and REQUESTS and REQUESTS[-1]["auth"] == f"Bearer {KEY}", p.stderr)

    # Importable functions
    sys.path.insert(0, str(HERE))
    os.environ["SOURCEPOLL_URL"] = url
    import sourcepoll_bridge as sb
    REQUESTS.clear()
    res = sb.send(member, "12", "From Python", thread_id=3)
    check("importable send()", REQUESTS and REQUESTS[-1]["body"] == {"body": "From Python", "threadId": 3}
          and res.get("ok") is True, str(REQUESTS))

    # Protected files and key secrecy
    after = {n: digest(member / n) for n in ("identity.txt", "memory.txt", "sourcepoll_key.txt")}
    check("identity.txt unchanged", before["identity.txt"] == after["identity.txt"])
    check("memory.txt unchanged", before["memory.txt"] == after["memory.txt"])
    check("sourcepoll_key.txt unchanged", before["sourcepoll_key.txt"] == after["sourcepoll_key.txt"])
    all_logs = ""
    for f in tmp.rglob("sourcepoll_bridge_log.jsonl"):
        all_logs += f.read_text(encoding="utf-8")
    check("log never contains the API key", KEY not in all_logs and OTHER_KEY not in all_logs)
    check("log records every action",
          {"whoami", "inbox", "read", "send", "dm", "bell", "tools-json"} <= {e["action"] for e in log_lines(member)})

    for f in (BRIDGE, HERE / "README_SECTION.md"):
        if f.exists():
            txt = f.read_text(encoding="utf-8")
            check(f"no em or en dashes in {f.name}", "\u2013" not in txt and "\u2014" not in txt)

    server.shutdown()
    print(f"\n{passed} passed, {failed} failed, {passed + failed} checks")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
