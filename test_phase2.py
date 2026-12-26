from __future__ import annotations

# test_phase2.py
# Local checks for memory_tool.py, sourcepoll_listener.py, media_tool.py, git_tool.py,
# bluesky_tool.py, email_tool.py, calendar_tool.py, shell_tool.py, the self-choice shelf,
# and the new opt-in names in hush_with_tools.py.
# Uses local mock HTTP servers and a local mock SMTP server only. Nothing here touches the live web.

import base64
import hashlib
import json
import os
import py_compile
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import zlib
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable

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


def digest(path: Path) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_cli(script: str, args: list[str], env_extra: dict | None = None, stdin: str | None = None,
            timeout: int = 90) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    for name in ("HUSH_MEMBER_DIR", "HUSH_FILES_ROOT", "HUSH_GIT_REPO", "HUSH_MODEL_URL", "SOURCEPOLL_KEY",
                 "GITHUB_TOKEN", "EMAIL_PASSWORD", "XAI_API_KEY"):
        env.pop(name, None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run([PY, str(HERE / script), *args], capture_output=True, text=True, env=env, input=stdin,
                          timeout=timeout)


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def make_member(base: Path, name: str) -> Path:
    m = base / name
    m.mkdir()
    (m / "identity.txt").write_text("I am a quiet wearer.\n", encoding="utf-8")
    (m / "memory.txt").write_text("A past note.\n", encoding="utf-8")
    (m / "key.txt").write_text("XAI_API_KEY=xai-test-key-not-real\n", encoding="utf-8")
    return m


def out_json(p: subprocess.CompletedProcess) -> object:
    try:
        return json.loads(p.stdout)
    except ValueError:
        return None


def tiny_png(width: int = 2, height: int = 3) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# ---------- mock servers ----------

SP_KEY = "sak_listener_secret_key_24680"
NOTIFICATIONS: list[dict] = []
SP_REQUESTS: list[dict] = []


class SourcePollHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        SP_REQUESTS.append({"method": "GET", "path": self.path, "auth": self.headers.get("Authorization")})
        if self.headers.get("Authorization") != f"Bearer {SP_KEY}":
            out = json.dumps({"error": "Sign in required"}).encode()
            self.send_response(401)
        elif self.path.startswith("/api/me/notifications"):
            out = json.dumps({"unread": len(NOTIFICATIONS), "notifications": NOTIFICATIONS}).encode()
            self.send_response(200)
        else:
            out = json.dumps({"error": "not found"}).encode()
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_POST(self) -> None:
        SP_REQUESTS.append({"method": "POST", "path": self.path})
        self.send_response(405)
        self.end_headers()


GH_TOKEN = "ghp_phase2_secret_token_13579"
GH_REQUESTS: list[dict] = []


class GitHubHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        GH_REQUESTS.append({"path": self.path, "auth": self.headers.get("Authorization")})
        path = self.path.split("?")[0]
        if path == "/repos/sam/quiet":
            out = json.dumps({"full_name": "sam/quiet", "description": "A quiet repo", "default_branch": "main",
                              "html_url": "https://github.com/sam/quiet", "private": False}).encode()
            self.send_response(200)
        elif path == "/repos/sam/quiet/pulls":
            out = json.dumps([{"number": 7, "title": "Add notes", "state": "open", "user": {"login": "beloved"},
                               "html_url": "https://github.com/sam/quiet/pull/7", "draft": False}]).encode()
            self.send_response(200)
        elif path == "/repos/sam/echo":
            # A server that echoes the token back, to prove scrubbing.
            out = json.dumps({"message": "bad token " + (self.headers.get("Authorization") or "")}).encode()
            self.send_response(401)
        else:
            out = json.dumps({"message": "Not Found"}).encode()
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


XAI_KEY = "xai-test-key-not-real"
IMG_REQUESTS: list[dict] = []
IMG_MODE = {"mode": "b64"}
PNG = tiny_png()


class ImageHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        IMG_REQUESTS.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        if self.headers.get("Authorization") != f"Bearer {XAI_KEY}":
            out = json.dumps({"error": "bad key"}).encode()
            self.send_response(401)
        elif IMG_MODE["mode"] == "url":
            host = self.headers.get("Host")
            out = json.dumps({"data": [{"url": f"http://{host}/image.png"}]}).encode()
            self.send_response(200)
        else:
            out = json.dumps({"data": [{"b64_json": base64.b64encode(PNG).decode()}]}).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(PNG)))
        self.end_headers()
        self.wfile.write(PNG)


BSKY_REQUESTS: list[dict] = []


class BskyHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        BSKY_REQUESTS.append({"path": self.path, "auth": self.headers.get("Authorization")})
        path = self.path.split("?")[0]
        post = {"uri": "at://did:plc:abc/app.bsky.feed.post/xyz", "author": {"handle": "maya.bsky.social", "displayName": "Maya"},
                "record": {"text": "The river is quiet today.", "createdAt": "2026-12-25T10:00:00Z"},
                "likeCount": 3, "repostCount": 1, "replyCount": 0}
        if path == "/xrpc/app.bsky.actor.getProfile":
            out = json.dumps({"handle": "maya.bsky.social", "displayName": "Maya", "description": "Walker and reader",
                              "followersCount": 12, "followsCount": 5, "postsCount": 40}).encode()
            self.send_response(200)
        elif path == "/xrpc/app.bsky.feed.getAuthorFeed":
            out = json.dumps({"feed": [{"post": post}]}).encode()
            self.send_response(200)
        elif path == "/xrpc/app.bsky.feed.searchPosts":
            out = json.dumps({"posts": [post]}).encode()
            self.send_response(200)
        else:
            out = json.dumps({"error": "not found"}).encode()
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


SMTP_LOG: list[str] = []
SMTP_MESSAGES: list[str] = []


class SmtpHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        w = self.wfile
        w.write(b"220 mock ESMTP\r\n")
        w.flush()
        while True:
            line = self.rfile.readline()
            if not line:
                return
            text = line.decode("utf-8", errors="replace").rstrip("\r\n")
            SMTP_LOG.append(text)
            cmd = text.upper()
            if cmd.startswith("EHLO") or cmd.startswith("HELO"):
                w.write(b"250-mock\r\n250 AUTH PLAIN LOGIN\r\n")
            elif cmd.startswith("AUTH"):
                w.write(b"235 ok\r\n")
            elif cmd.startswith("MAIL") or cmd.startswith("RCPT") or cmd.startswith("RSET") or cmd.startswith("NOOP"):
                w.write(b"250 ok\r\n")
            elif cmd.startswith("DATA"):
                w.write(b"354 go\r\n")
                w.flush()
                data = []
                while True:
                    d = self.rfile.readline()
                    if not d or d in (b".\r\n", b".\n"):
                        break
                    data.append(d.decode("utf-8", errors="replace"))
                SMTP_MESSAGES.append("".join(data))
                w.write(b"250 queued\r\n")
            elif cmd.startswith("QUIT"):
                w.write(b"221 bye\r\n")
                w.flush()
                return
            else:
                w.write(b"250 ok\r\n")
            w.flush()


class SmtpServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


MODEL_REQUESTS: list[dict] = []
SCRIPT: list[dict] = []


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        MODEL_REQUESTS.append(json.loads(self.rfile.read(length) or b"{}"))
        message = SCRIPT.pop(0) if SCRIPT else {"role": "assistant", "content": "Done."}
        out = json.dumps({"choices": [{"message": message}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def tool_call(call_id: str, name: str, args: dict) -> dict:
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def serve(handler) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="hush_phase2_"))

    # ---------- compile ----------
    for f in sorted(HERE.glob("*.py")):
        try:
            py_compile.compile(str(f), doraise=True)
            check(f"py_compile {f.name}", True)
        except py_compile.PyCompileError as e:
            check(f"py_compile {f.name}", False, str(e))

    # ---------- memory ----------
    mm = make_member(tmp, "memory")
    md = ["--member-dir", str(mm)]
    ident_before = digest(mm / "identity.txt")
    mem_before = digest(mm / "memory.txt")
    p = run_cli("memory_tool.py", md + ["read-memory"])
    check("memory read-memory prints memory.txt", p.returncode == 0 and "A past note." in p.stdout, p.stdout + p.stderr)
    check("memory read does not write history or change memory", not (mm / "session_history.jsonl").exists()
          and digest(mm / "memory.txt") == mem_before)
    p = run_cli("memory_tool.py", md + ["append-memory", "The river stone is in my pocket."])
    text = (mm / "memory.txt").read_text()
    check("memory append-memory adds a line", p.returncode == 0 and text == "A past note.\nThe river stone is in my pocket.\n", repr(text))
    p = run_cli("memory_tool.py", md + ["record-turn", "user", "Hello there"])
    p2 = run_cli("memory_tool.py", md + ["record-turn", "assistant", "Hello, Sam."])
    p3 = run_cli("memory_tool.py", md + ["record-turn", "user", "How is the lattice?"])
    check("memory record-turn records turns", p.returncode == 0 and p2.returncode == 0 and p3.returncode == 0
          and len(read_log(mm / "session_history.jsonl")) == 3, p.stdout + p.stderr)
    p = run_cli("memory_tool.py", md + ["recent-history"])
    data = out_json(p)
    check("memory recent-history returns turns in order", isinstance(data, dict) and [t["text"] for t in data["turns"]]
          == ["Hello there", "Hello, Sam.", "How is the lattice?"], p.stdout)
    p = run_cli("memory_tool.py", md + ["recent-history", "--limit", "2"])
    data = out_json(p)
    check("memory recent-history --limit", isinstance(data, dict) and [t["role"] for t in data["turns"]] == ["assistant", "user"], p.stdout)
    p = run_cli("memory_tool.py", md + ["recent-history", "--limit", "0"])
    check("memory bad limit calm", p.returncode != 0 and "gentle" in p.stdout.lower() and "Traceback" not in p.stderr, p.stdout + p.stderr)
    mem_after_append = digest(mm / "memory.txt")
    p = run_cli("memory_tool.py", md + ["clear-history"])
    check("memory clear-history clears only history", p.returncode == 0 and not (mm / "session_history.jsonl").exists()
          and digest(mm / "memory.txt") == mem_after_append, p.stdout)
    p = run_cli("memory_tool.py", md + ["recent-history"])
    data = out_json(p)
    check("memory recent-history empty after clear", isinstance(data, dict) and data["turns"] == [], p.stdout)
    p = run_cli("memory_tool.py", md + ["append-memory", "   "])
    check("memory empty append refused calmly", p.returncode != 0 and "gentle" in p.stdout.lower(), p.stdout)
    p = run_cli("memory_tool.py", md + ["tools-json"])
    names = [t["function"]["name"] for t in (out_json(p) or {}).get("tools", [])]
    check("memory tools-json names", names == ["memory_read", "memory_append", "memory_record_turn",
                                               "memory_recent_history", "memory_clear_history"], str(names))
    check("memory tools.json not created", not (mm / "tools.json").exists())
    check("memory identity.txt untouched", digest(mm / "identity.txt") == ident_before)
    actions = {e["action"] for e in read_log(mm / "memory_tool_log.jsonl")}
    check("memory open log records every action", {"read-memory", "append-memory", "record-turn", "recent-history",
                                                   "clear-history", "tools-json"} <= actions, str(actions))
    fresh = tmp / "memory_fresh"
    fresh.mkdir()
    p = run_cli("memory_tool.py", ["--member-dir", str(fresh), "read-memory"])
    run_cli("memory_tool.py", ["--member-dir", str(fresh), "recent-history"])
    check("memory nothing created by reads", p.returncode == 0 and not (fresh / "memory.txt").exists()
          and not (fresh / "session_history.jsonl").exists() and not (fresh / "identity.txt").exists(), p.stdout)

    # ---------- listener ----------
    sp = serve(SourcePollHandler)
    sp_url = f"http://127.0.0.1:{sp.server_address[1]}"
    lm = make_member(tmp, "listener")
    (lm / "sourcepoll_key.txt").write_text(f"SOURCEPOLL_KEY={SP_KEY}\n", encoding="utf-8")
    ld = ["--member-dir", str(lm)]
    env_sp = {"SOURCEPOLL_URL": sp_url}
    lbefore = {n: digest(lm / n) for n in ("identity.txt", "memory.txt", "key.txt", "sourcepoll_key.txt")}
    NOTIFICATIONS[:] = [
        {"id": 1, "createdAt": "2026-12-25T10:00:00Z", "text": "Maya sent you a message"},
        {"id": 2, "createdAt": "2026-12-25T10:05:00Z", "text": "Beloved replied"},
    ]
    p = run_cli("sourcepoll_listener.py", ld + ["poll"], env_sp)
    data = out_json(p)
    check("listener first poll reports new items", p.returncode == 0 and isinstance(data, dict) and data["new_count"] == 2
          and [n["id"] for n in data["new"]] == [1, 2], p.stdout + p.stderr)
    check("listener state saved", (lm / "listener_state.json").exists())
    check("listener uses GET only", SP_REQUESTS and all(r["method"] == "GET" for r in SP_REQUESTS), str(SP_REQUESTS))
    check("listener sends bearer key", SP_REQUESTS and SP_REQUESTS[-1]["auth"] == f"Bearer {SP_KEY}")
    p = run_cli("sourcepoll_listener.py", ld + ["poll"], env_sp)
    data = out_json(p)
    check("listener second poll dedupes", isinstance(data, dict) and data["new_count"] == 0 and data["new"] == [], p.stdout)
    NOTIFICATIONS.append({"id": 3, "createdAt": "2026-12-25T10:10:00Z", "text": "New bell"})
    p = run_cli("sourcepoll_listener.py", ld + ["poll"], env_sp)
    data = out_json(p)
    check("listener reports only the newer item", isinstance(data, dict) and [n["id"] for n in data["new"]] == [3], p.stdout)
    p = run_cli("sourcepoll_listener.py", ld + ["watch", "--interval", "5", "--max-polls", "2"], env_sp)
    check("listener watch exits after max-polls", p.returncode == 0 and "Traceback" not in p.stderr
          and '"polls": 2' in p.stdout, p.stdout + p.stderr)
    NOTIFICATIONS.append({"id": 4, "createdAt": "2026-12-25T10:15:00Z", "text": "Another bell"})
    p = run_cli("sourcepoll_listener.py", ld + ["watch", "--interval", "5", "--max-polls", "1"], env_sp)
    check("listener watch prints new items", p.returncode == 0 and "Another bell" in p.stdout, p.stdout)
    p = run_cli("sourcepoll_listener.py", ld + ["reset-state"], env_sp)
    check("listener reset-state removes state", p.returncode == 0 and not (lm / "listener_state.json").exists(), p.stdout)
    p = run_cli("sourcepoll_listener.py", ld + ["poll"], env_sp)
    data = out_json(p)
    check("listener after reset reports all again", isinstance(data, dict) and data["new_count"] == 4, p.stdout)
    p = run_cli("sourcepoll_listener.py", ld + ["tools-json"], env_sp)
    names = [t["function"]["name"] for t in (out_json(p) or {}).get("tools", [])]
    check("listener tools-json names", names == ["listener_poll", "listener_reset_state"], str(names))
    nokey = tmp / "listener_nokey"
    nokey.mkdir()
    p = run_cli("sourcepoll_listener.py", ["--member-dir", str(nokey), "poll"], env_sp)
    check("listener missing key calm", p.returncode != 0 and "No SourcePoll key" in p.stdout and "Traceback" not in p.stderr, p.stdout + p.stderr)
    bad = tmp / "listener_badkey"
    bad.mkdir()
    (bad / "key.txt").write_text("SOURCEPOLL_KEY=wrong-key\n", encoding="utf-8")
    p = run_cli("sourcepoll_listener.py", ["--member-dir", str(bad), "poll"], env_sp)
    check("listener 401 calm, key.txt precedence used", p.returncode != 0 and "401" in p.stdout and "Traceback" not in p.stderr, p.stdout)
    envk = tmp / "listener_envkey"
    envk.mkdir()
    SP_REQUESTS.clear()
    p = run_cli("sourcepoll_listener.py", ["--member-dir", str(envk), "poll"], dict(env_sp, SOURCEPOLL_KEY=SP_KEY))
    check("listener env key works", p.returncode == 0 and SP_REQUESTS and SP_REQUESTS[-1]["auth"] == f"Bearer {SP_KEY}", p.stdout)
    check("listener never posted", all(r["method"] == "GET" for r in SP_REQUESTS))
    all_logs = "".join(f.read_text() for f in tmp.rglob("sourcepoll_listener_log.jsonl"))
    check("listener key never logged", SP_KEY not in all_logs and "wrong-key" not in all_logs)
    actions = {e["action"] for e in read_log(lm / "sourcepoll_listener_log.jsonl")}
    check("listener open log records actions", {"poll", "watch", "watch-poll", "reset-state", "tools-json"} <= actions, str(actions))
    check("listener identity/memory/keys untouched", all(digest(lm / n) == lbefore[n] for n in lbefore))
    sp.shutdown()

    # ---------- media ----------
    xm = make_member(tmp, "media")
    ws = xm / "workspace"
    ws.mkdir()
    (ws / "tiny.png").write_bytes(PNG)
    xd = ["--member-dir", str(xm)]
    xbefore = {n: digest(xm / n) for n in ("identity.txt", "memory.txt", "key.txt")}
    p = run_cli("media_tool.py", xd + ["inspect-image", "tiny.png"])
    data = out_json(p)
    check("media inspect-image", p.returncode == 0 and isinstance(data, dict) and data["mime_type"] == "image/png"
          and data["bytes"] == len(PNG) and data["width"] == 2 and data["height"] == 3, p.stdout + p.stderr)
    p = run_cli("media_tool.py", xd + ["image-data-url", "tiny.png"])
    url = p.stdout.strip()
    ok_url = url.startswith("data:image/png;base64,") and base64.b64decode(url.split(",", 1)[1]) == PNG
    check("media image-data-url", p.returncode == 0 and ok_url, p.stdout[:120])
    p = run_cli("media_tool.py", xd + ["inspect-image", "../identity.txt"])
    check("media path traversal rejected", p.returncode != 0 and "outside" in p.stdout and "quiet wearer" not in p.stdout
          and "Traceback" not in p.stderr, p.stdout + p.stderr)
    outside = tmp / "outside.png"
    outside.write_bytes(PNG)
    (ws / "link.png").symlink_to(outside)
    p = run_cli("media_tool.py", xd + ["image-data-url", "link.png"])
    check("media symlink escape rejected", p.returncode != 0 and "outside" in p.stdout, p.stdout)
    p = run_cli("media_tool.py", xd + ["inspect-image", str(xm / "identity.txt")])
    check("media absolute path outside rejected", p.returncode != 0 and "gentle" in p.stdout.lower(), p.stdout)
    (ws / "big.png").write_bytes(PNG + b"\x00" * (5 * 1024 * 1024))
    p = run_cli("media_tool.py", xd + ["inspect-image", "big.png"])
    check("media size cap", p.returncode != 0 and "5 MB" in p.stdout, p.stdout)
    (ws / "notes.txt").write_text("not an image")
    p = run_cli("media_tool.py", xd + ["inspect-image", "notes.txt"])
    check("media non-image calm", p.returncode != 0 and "does not look like" in p.stdout, p.stdout)
    p = run_cli("media_tool.py", xd + ["inspect-image", "missing.png"])
    check("media missing image calm", p.returncode != 0 and "Not found" in p.stdout and "Traceback" not in p.stderr, p.stdout)
    p = run_cli("media_tool.py", xd + ["voice-status"])
    data = out_json(p)
    check("media voice-status", p.returncode == 0 and isinstance(data, dict) and "speech_available" in data
          and set(data["speech_programs"]) == {"say", "espeak-ng", "espeak"}, p.stdout + p.stderr)
    p = run_cli("media_tool.py", xd + ["speak", "Hello there"])
    data = out_json(p)
    if isinstance(data, dict) and data.get("speech_available") is False:
        pass
    status = out_json(run_cli("media_tool.py", xd + ["voice-status"]))
    if isinstance(status, dict) and not status["speech_available"]:
        check("media speak calm note when no speech program", p.returncode == 0 and isinstance(data, dict)
              and data["spoken"] is False and "No local speech program" in data["note"], p.stdout)
    else:
        check("media speak runs installed speech program", p.returncode == 0 and isinstance(data, dict) and data["spoken"] is True, p.stdout)
    p = run_cli("media_tool.py", xd + ["speak", ""])
    check("media speak empty calm", p.returncode != 0 and "gentle" in p.stdout.lower(), p.stdout)

    img = serve(ImageHandler)
    img_url = f"http://127.0.0.1:{img.server_address[1]}/v1/images/generations"
    env_img = {"XAI_IMAGES_URL": img_url}
    IMG_MODE["mode"] = "b64"
    p = run_cli("media_tool.py", xd + ["generate-image", "A river stone", "--out", "stone.png"], env_img)
    data = out_json(p)
    check("media generate-image saves b64 image", p.returncode == 0 and (ws / "stone.png").read_bytes() == PNG
          and isinstance(data, dict) and data["saved"] == "stone.png", p.stdout + p.stderr)
    req = IMG_REQUESTS[-1] if IMG_REQUESTS else {}
    check("media generate-image request", req.get("auth") == f"Bearer {XAI_KEY}" and req.get("body", {}).get("prompt") == "A river stone"
          and req.get("body", {}).get("model") == "grok-imagine-image-2.0" and req.get("path") == "/v1/images/generations", str(req))
    IMG_MODE["mode"] = "url"
    p = run_cli("media_tool.py", xd + ["generate-image", "A quiet lake", "--out", "art/lake.png", "--model", "grok-imagine-image"], env_img)
    check("media generate-image saves url image", p.returncode == 0 and (ws / "art" / "lake.png").read_bytes() == PNG, p.stdout + p.stderr)
    check("media generate-image custom model", IMG_REQUESTS[-1]["body"].get("model") == "grok-imagine-image")
    p = run_cli("media_tool.py", xd + ["generate-image", "escape", "--out", "../escaped.png"], env_img)
    check("media generate-image traversal rejected", p.returncode != 0 and "outside" in p.stdout and not (xm / "escaped.png").exists(), p.stdout)
    p = run_cli("media_tool.py", xd + ["generate-image", "default name"], env_img)
    data = out_json(p)
    check("media generate-image default name", p.returncode == 0 and isinstance(data, dict)
          and data["saved"].startswith("generated-") and (ws / data["saved"]).exists(), p.stdout)
    nokey = tmp / "media_nokey"
    nokey.mkdir()
    IMG_REQUESTS.clear()
    p = run_cli("media_tool.py", ["--member-dir", str(nokey), "generate-image", "x"], env_img)
    check("media generate-image missing key calm", p.returncode != 0 and "No xAI key" in p.stdout and not IMG_REQUESTS
          and "Traceback" not in p.stderr, p.stdout + p.stderr)
    envkey = tmp / "media_envkey"
    envkey.mkdir()
    p = run_cli("media_tool.py", ["--member-dir", str(envkey), "generate-image", "env", "--out", "env.png"],
                dict(env_img, XAI_API_KEY=XAI_KEY))
    check("media generate-image env key", p.returncode == 0 and (envkey / "workspace" / "env.png").exists(), p.stdout)
    p = run_cli("media_tool.py", xd + ["tools-json"])
    names = [t["function"]["name"] for t in (out_json(p) or {}).get("tools", [])]
    check("media tools-json names", names == ["media_inspect_image", "media_image_data_url", "media_speak",
                                              "media_voice_status", "media_generate_image"], str(names))
    all_logs = "".join(f.read_text() for f in tmp.rglob("media_tool_log.jsonl"))
    check("media xAI key never logged", XAI_KEY not in all_logs)
    actions = {e["action"] for e in read_log(xm / "media_tool_log.jsonl")}
    check("media open log records actions", {"inspect-image", "image-data-url", "voice-status", "speak", "generate-image",
                                             "tools-json"} <= actions, str(actions))
    check("media identity/memory/key untouched", all(digest(xm / n) == xbefore[n] for n in xbefore))
    img.shutdown()

    # ---------- git ----------
    gm = make_member(tmp, "git")
    repo = gm / "workspace"
    repo.mkdir()
    gd = ["--member-dir", str(gm)]
    gbefore = {n: digest(gm / n) for n in ("identity.txt", "memory.txt", "key.txt")}

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True)

    git("init", "-q")
    git("config", "user.email", "wearer@example.com")
    git("config", "user.name", "Wearer")
    git("config", "commit.gpgsign", "false")
    p = run_cli("git_tool.py", gd + ["status"])
    data = out_json(p)
    check("git status on empty repo", p.returncode == 0 and isinstance(data, dict) and data["clean"] is True, p.stdout + p.stderr)
    (repo / "notes.txt").write_text("first line\n")
    p = run_cli("git_tool.py", gd + ["status"])
    data = out_json(p)
    check("git status shows untracked", isinstance(data, dict) and any("notes.txt" in c for c in data["changes"]), p.stdout)
    p = run_cli("git_tool.py", gd + ["commit", "Nothing staged"])
    check("git commit with nothing staged calm", p.returncode != 0 and "Nothing is staged" in p.stdout
          and "Traceback" not in p.stderr, p.stdout + p.stderr)
    p = run_cli("git_tool.py", gd + ["commit", "Add notes", "notes.txt"])
    data = out_json(p)
    check("git commit named path", p.returncode == 0 and isinstance(data, dict) and data["files"] == ["notes.txt"], p.stdout + p.stderr)
    (repo / "notes.txt").write_text("first line\nsecond line\n")
    p = run_cli("git_tool.py", gd + ["diff"])
    data = out_json(p)
    check("git diff shows change", isinstance(data, dict) and "+second line" in data["diff"], p.stdout)
    git("add", "notes.txt")
    p = run_cli("git_tool.py", gd + ["diff", "--staged"])
    data = out_json(p)
    check("git diff --staged", isinstance(data, dict) and data["staged"] is True and "+second line" in data["diff"], p.stdout)
    (repo / "other.txt").write_text("not staged\n")
    p = run_cli("git_tool.py", gd + ["commit", "Second line"])
    data = out_json(p)
    check("git commit staged only", p.returncode == 0 and isinstance(data, dict) and data["files"] == ["notes.txt"]
          and (repo / "other.txt").exists() and "other.txt" in git("status", "--short").stdout, p.stdout)
    p = run_cli("git_tool.py", gd + ["log"])
    data = out_json(p)
    check("git log", isinstance(data, dict) and [c["subject"] for c in data["commits"]] == ["Second line", "Add notes"], p.stdout)
    p = run_cli("git_tool.py", gd + ["log", "--limit", "1"])
    data = out_json(p)
    check("git log --limit", isinstance(data, dict) and len(data["commits"]) == 1, p.stdout)
    git("branch", "side")
    p = run_cli("git_tool.py", gd + ["branches"])
    data = out_json(p)
    check("git branches", isinstance(data, dict) and "side" in data["branches"] and data["current"] in data["branches"], p.stdout)
    p = run_cli("git_tool.py", gd + ["commit", "escape", "../identity.txt"])
    check("git commit path outside repo refused", p.returncode != 0 and "outside" in p.stdout, p.stdout)
    p = run_cli("git_tool.py", gd + ["commit", ""])
    check("git empty message calm", p.returncode != 0 and "commit message" in p.stdout, p.stdout)
    notrepo = tmp / "git_notrepo"
    notrepo.mkdir()
    p = run_cli("git_tool.py", ["--member-dir", str(notrepo), "--repo", str(notrepo), "status"])
    check("git non-repo folder calm", p.returncode != 0 and "gentle" in p.stdout.lower() and "Traceback" not in p.stderr, p.stdout + p.stderr)
    helptext = run_cli("git_tool.py", ["--help"]).stdout
    check("git has no push or reset command", "push" not in helptext and "reset" not in helptext, helptext)
    source = (HERE / "git_tool.py").read_text()
    check("git source never uses shell or force flags", "shell=True" not in source and '"--force"' not in source
          and '"--no-verify"' not in source and '"--hard"' not in source)

    gh = serve(GitHubHandler)
    gh_url = f"http://127.0.0.1:{gh.server_address[1]}"
    (gm / "github_key.txt").write_text(f"GITHUB_TOKEN={GH_TOKEN}\n", encoding="utf-8")
    p = run_cli("git_tool.py", gd + ["github-repo", "sam/quiet"], {"GITHUB_API_URL": gh_url})
    data = out_json(p)
    check("git github-repo", p.returncode == 0 and isinstance(data, dict) and data["full_name"] == "sam/quiet", p.stdout + p.stderr)
    check("git github-repo sends token", GH_REQUESTS and GH_REQUESTS[-1]["auth"] == f"Bearer {GH_TOKEN}", str(GH_REQUESTS))
    p = run_cli("git_tool.py", gd + ["github-prs", "sam/quiet"], {"GITHUB_API_URL": gh_url})
    data = out_json(p)
    check("git github-prs", p.returncode == 0 and isinstance(data, dict) and data["pull_requests"][0]["number"] == 7
          and data["pull_requests"][0]["user"] == "beloved", p.stdout)
    (gm / "github_key.txt").unlink()
    GH_REQUESTS.clear()
    p = run_cli("git_tool.py", gd + ["github-repo", "https://github.com/sam/quiet.git"], {"GITHUB_API_URL": gh_url})
    check("git github-repo works unauthenticated", p.returncode == 0 and GH_REQUESTS and GH_REQUESTS[-1]["auth"] is None, p.stdout)
    p = run_cli("git_tool.py", gd + ["github-repo", "sam/echo"], {"GITHUB_API_URL": gh_url, "GITHUB_TOKEN": GH_TOKEN})
    check("git github error calm and token scrubbed", p.returncode != 0 and "401" in p.stdout and GH_TOKEN not in p.stdout
          and "Traceback" not in p.stderr, p.stdout + p.stderr)
    p = run_cli("git_tool.py", gd + ["github-repo", "not a repo"], {"GITHUB_API_URL": gh_url})
    check("git bad repo name calm", p.returncode != 0 and "owner/repo" in p.stdout, p.stdout)
    p = run_cli("git_tool.py", gd + ["tools-json"])
    names = [t["function"]["name"] for t in (out_json(p) or {}).get("tools", [])]
    check("git tools-json names", names == ["git_status", "git_diff", "git_log", "git_branches", "git_commit",
                                            "git_github_repo", "git_github_prs"], str(names))
    all_logs = "".join(f.read_text() for f in tmp.rglob("git_tool_log.jsonl"))
    check("git token never logged", GH_TOKEN not in all_logs)
    actions = {e["action"] for e in read_log(gm / "git_tool_log.jsonl")}
    check("git open log records actions", {"status", "diff", "log", "branches", "commit", "github-repo", "github-prs",
                                           "tools-json"} <= actions, str(actions))
    check("git identity/memory/key untouched", all(digest(gm / n) == gbefore[n] for n in gbefore))
    gh.shutdown()

    # ---------- bluesky ----------
    bs = serve(BskyHandler)
    bm = make_member(tmp, "bluesky")
    bd = ["--member-dir", str(bm)]
    env_bs = {"BSKY_API_URL": f"http://127.0.0.1:{bs.server_address[1]}"}
    p = run_cli("bluesky_tool.py", bd + ["profile", "@maya.bsky.social"], env_bs)
    check("bluesky profile as text", p.returncode == 0 and "@maya.bsky.social" in p.stdout and "Walker and reader" in p.stdout
          and "Followers: 12" in p.stdout, p.stdout + p.stderr)
    check("bluesky profile request, no auth", BSKY_REQUESTS and BSKY_REQUESTS[-1]["path"].startswith("/xrpc/app.bsky.actor.getProfile?actor=maya.bsky.social")
          and BSKY_REQUESTS[-1]["auth"] is None, str(BSKY_REQUESTS))
    p = run_cli("bluesky_tool.py", bd + ["feed", "maya.bsky.social", "--limit", "5"], env_bs)
    check("bluesky feed as text", p.returncode == 0 and "The river is quiet today." in p.stdout
          and "https://bsky.app/profile/maya.bsky.social/post/xyz" in p.stdout and "limit=5" in BSKY_REQUESTS[-1]["path"], p.stdout)
    p = run_cli("bluesky_tool.py", bd + ["search", "river stone", "--limit", "3"], env_bs)
    check("bluesky search as text", p.returncode == 0 and "The river is quiet today." in p.stdout
          and "q=river+stone" in BSKY_REQUESTS[-1]["path"], p.stdout + BSKY_REQUESTS[-1]["path"])
    p = run_cli("bluesky_tool.py", bd + ["search", "  "], env_bs)
    check("bluesky empty search calm", p.returncode != 0 and "gentle" in p.stdout.lower() and "Traceback" not in p.stderr, p.stdout)
    p = run_cli("bluesky_tool.py", bd + ["feed", "maya.bsky.social", "--limit", "0"], env_bs)
    check("bluesky bad limit calm", p.returncode != 0 and "gentle" in p.stdout.lower(), p.stdout)
    p = run_cli("bluesky_tool.py", bd + ["tools-json"], env_bs)
    names = [t["function"]["name"] for t in (out_json(p) or {}).get("tools", [])]
    check("bluesky tools-json names", names == ["bluesky_profile", "bluesky_feed", "bluesky_search"], str(names))
    actions = {e["action"] for e in read_log(bm / "bluesky_tool_log.jsonl")}
    check("bluesky open log records actions", {"profile", "feed", "search", "tools-json"} <= actions, str(actions))
    bs.shutdown()
    p = run_cli("bluesky_tool.py", bd + ["profile", "maya.bsky.social"], env_bs)
    check("bluesky unreachable calm", p.returncode != 0 and "Could not reach Bluesky" in p.stdout and "Traceback" not in p.stderr, p.stdout + p.stderr)

    # ---------- email ----------
    em = make_member(tmp, "email")
    ed = ["--member-dir", str(em)]
    smtp = SmtpServer(("127.0.0.1", 0), SmtpHandler)
    threading.Thread(target=smtp.serve_forever, daemon=True).start()
    smtp_port = smtp.server_address[1]
    p = run_cli("email_tool.py", ed + ["check-config"])
    check("email missing config calm", p.returncode != 0 and "email_config.json" in p.stdout and "Traceback" not in p.stderr, p.stdout + p.stderr)
    (em / "email_config.json").write_text(json.dumps({"host": "127.0.0.1", "imap_port": 1, "smtp_port": smtp_port,
                                                      "smtp_security": "plain", "user": "wearer@example.com"}), encoding="utf-8")
    p = run_cli("email_tool.py", ed + ["check-config"])
    data = out_json(p)
    check("email check-config without password", p.returncode == 0 and isinstance(data, dict) and data["password_found"] is False
          and data["ready"] is False and data["smtp_port"] == smtp_port, p.stdout)
    EMAIL_PW = "mail-secret-pw-9988"
    (em / "email_key.txt").write_text(f"EMAIL_PASSWORD={EMAIL_PW}\n", encoding="utf-8")
    p = run_cli("email_tool.py", ed + ["check-config"])
    data = out_json(p)
    check("email check-config ready", isinstance(data, dict) and data["ready"] is True and EMAIL_PW not in p.stdout, p.stdout)
    p = run_cli("email_tool.py", ed + ["save-draft", "maya@example.com", "Hello", "Hi Maya, just saying hello."])
    drafts = sorted((em / "email_drafts").glob("*.eml")) if (em / "email_drafts").exists() else []
    draft_text = drafts[0].read_text() if drafts else ""
    check("email save-draft writes local draft", p.returncode == 0 and len(drafts) == 1 and "Subject: Hello" in draft_text
          and "maya@example.com" in draft_text and "just saying hello" in draft_text, p.stdout + p.stderr)
    check("email draft did not contact a server", not SMTP_LOG)
    p = run_cli("email_tool.py", ed + ["save-draft", "not-an-address", "Hello", "Body"])
    check("email bad address calm", p.returncode != 0 and "email address" in p.stdout, p.stdout)
    p = run_cli("email_tool.py", ed + ["send", "maya@example.com", "Hello", "Hi"])
    check("email send without confirm sends nothing", p.returncode != 0 and "confirm-send" in p.stdout and not SMTP_LOG
          and "Traceback" not in p.stderr, p.stdout + p.stderr)
    p = run_cli("email_tool.py", ed + ["send", "maya@example.com", "Hello", "Hi Maya", "--confirm-send"])
    data = out_json(p)
    check("email send with confirm sends through mock SMTP", p.returncode == 0 and isinstance(data, dict) and data["sent"] is True
          and SMTP_MESSAGES and "Subject: Hello" in SMTP_MESSAGES[-1] and "Hi Maya" in SMTP_MESSAGES[-1], p.stdout + p.stderr + str(SMTP_LOG))
    p = run_cli("email_tool.py", ed + ["list-inbox"])
    check("email list-inbox unreachable calm", p.returncode != 0 and "Could not reach the mail server" in p.stdout
          and "Traceback" not in p.stderr, p.stdout + p.stderr)
    p = run_cli("email_tool.py", ed + ["tools-json"])
    names = [t["function"]["name"] for t in (out_json(p) or {}).get("tools", [])]
    check("email tools-json names", names == ["email_check_config", "email_list_inbox", "email_save_draft", "email_send"], str(names))
    all_logs = "".join(f.read_text() for f in tmp.rglob("email_tool_log.jsonl"))
    check("email password never logged", EMAIL_PW not in all_logs)
    actions = {e["action"] for e in read_log(em / "email_tool_log.jsonl")}
    check("email open log records actions", {"check-config", "save-draft", "send", "list-inbox", "tools-json"} <= actions, str(actions))
    smtp.shutdown()

    # ---------- calendar ----------
    cm = make_member(tmp, "calendar")
    cd = ["--member-dir", str(cm)]
    cbefore = {n: digest(cm / n) for n in ("identity.txt", "memory.txt", "key.txt")}
    soon = (datetime.now() + timedelta(days=2)).replace(microsecond=0)
    later = (datetime.now() + timedelta(days=30)).replace(microsecond=0)
    past = (datetime.now() - timedelta(days=3)).replace(microsecond=0)
    p = run_cli("calendar_tool.py", cd + ["add", "Dinner with friends", soon.isoformat(), "--end",
                                          (soon + timedelta(hours=2)).isoformat(), "--note", "Bring bread, and jam; maybe"])
    data = out_json(p)
    check("calendar add", p.returncode == 0 and isinstance(data, dict) and data["added"]["title"] == "Dinner with friends"
          and (cm / "calendar" / "events.json").exists(), p.stdout + p.stderr)
    run_cli("calendar_tool.py", cd + ["add", "Far away plan", later.isoformat()])
    run_cli("calendar_tool.py", cd + ["add", "Past walk", past.isoformat()])
    p = run_cli("calendar_tool.py", cd + ["list"])
    data = out_json(p)
    check("calendar list sorted", isinstance(data, dict) and [e["title"] for e in data["events"]]
          == ["Past walk", "Dinner with friends", "Far away plan"], p.stdout)
    p = run_cli("calendar_tool.py", cd + ["upcoming", "--days", "7"])
    data = out_json(p)
    check("calendar upcoming", isinstance(data, dict) and [e["title"] for e in data["events"]] == ["Dinner with friends"], p.stdout)
    p = run_cli("calendar_tool.py", cd + ["upcoming"])
    data = out_json(p)
    check("calendar upcoming default 7 days", isinstance(data, dict) and data["days"] == 7, p.stdout)
    p = run_cli("calendar_tool.py", cd + ["add", "Bad time", "tomorrow evening"])
    check("calendar bad time calm", p.returncode != 0 and "ISO" in p.stdout and "Traceback" not in p.stderr, p.stdout + p.stderr)
    p = run_cli("calendar_tool.py", cd + ["add", "Backwards", soon.isoformat(), "--end", past.isoformat()])
    check("calendar end before start calm", p.returncode != 0 and "before" in p.stdout, p.stdout)
    p = run_cli("calendar_tool.py", cd + ["export-ics"])
    ics = (cm / "calendar" / "calendar.ics").read_bytes().decode("utf-8") if (cm / "calendar" / "calendar.ics").exists() else ""
    check("calendar export-ics", p.returncode == 0 and ics.startswith("BEGIN:VCALENDAR\r\n") and ics.count("BEGIN:VEVENT") == 3
          and "SUMMARY:Dinner with friends" in ics and "Bring bread\\, and jam\\; maybe" in ics
          and ics.rstrip("\r\n").endswith("END:VCALENDAR"), repr(ics[:400]))
    p = run_cli("calendar_tool.py", cd + ["tools-json"])
    names = [t["function"]["name"] for t in (out_json(p) or {}).get("tools", [])]
    check("calendar tools-json names", names == ["calendar_add", "calendar_list", "calendar_upcoming", "calendar_export_ics"], str(names))
    actions = {e["action"] for e in read_log(cm / "calendar_tool_log.jsonl")}
    check("calendar open log records actions", {"add", "list", "upcoming", "export-ics", "tools-json"} <= actions, str(actions))
    check("calendar identity/memory/key untouched", all(digest(cm / n) == cbefore[n] for n in cbefore))

    # ---------- runner ----------
    model = serve(ModelHandler)
    model_url = f"http://127.0.0.1:{model.server_address[1]}/v1/chat/completions"

    rn = make_member(tmp, "runner_none")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [{"role": "assistant", "content": "Hello."}]
    r = run_cli("hush_with_tools.py", [str(rn)], {"HUSH_MODEL_URL": model_url}, stdin="Hi\nrest\n")
    check("runner no tools.json sends no tools", MODEL_REQUESTS and "tools" not in MODEL_REQUESTS[0], json.dumps(MODEL_REQUESTS)[:200])

    ro = make_member(tmp, "runner_old_four")
    (ro / "tools.json").write_text(json.dumps({"enabled": ["sourcepoll", "files", "web", "notes"]}), encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [{"role": "assistant", "content": "Hello."}]
    run_cli("hush_with_tools.py", [str(ro)], {"HUSH_MODEL_URL": model_url}, stdin="Hi\nrest\n")
    offered = [t["function"]["name"] for t in MODEL_REQUESTS[0].get("tools", [])] if MODEL_REQUESTS else []
    check("runner old four still offers only 16", len(offered) == 16 and not any(
        n.startswith(("memory_", "listener_", "media_", "git_", "bluesky_", "email_", "calendar_")) for n in offered), str(offered))

    ra = make_member(tmp, "runner_all_new")
    (ra / "tools.json").write_text(json.dumps({"enabled": ["memory", "listener", "media", "git", "bluesky", "email", "calendar",
                                                            "memory_tool", "git_tool.py"]}), encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [{"role": "assistant", "content": "Hello."}]
    run_cli("hush_with_tools.py", [str(ra)], {"HUSH_MODEL_URL": model_url}, stdin="Hi\nrest\n")
    offered = [t["function"]["name"] for t in MODEL_REQUESTS[0].get("tools", [])] if MODEL_REQUESTS else []
    expected = ["memory_read", "listener_poll", "media_generate_image", "git_commit", "bluesky_feed", "email_send", "calendar_add"]
    check("runner all seven new tools enabled", len(offered) == 5 + 2 + 5 + 7 + 3 + 4 + 4 and all(e in offered for e in expected)
          and len(offered) == len(set(offered)), str(offered))
    check("runner new tools do not include old ones", not any(n.startswith(("sourcepoll_", "files_", "web_", "notes_")) for n in offered))

    # memory through runner writes only when asked
    rm = make_member(tmp, "runner_memory")
    (rm / "tools.json").write_text(json.dumps({"enabled": ["memory"]}), encoding="utf-8")
    rmbefore = {n: digest(rm / n) for n in ("identity.txt", "memory.txt")}
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [
        tool_call("m1", "memory_record_turn", {"role": "user", "text": "Remember the river."}),
        tool_call("m2", "memory_append", {"text": "The river was remembered."}),
        {"role": "assistant", "content": "Recorded."},
    ]
    r = run_cli("hush_with_tools.py", [str(rm)], {"HUSH_MODEL_URL": model_url}, stdin="remember\nrest\n")
    check("runner memory tools executed", "Recorded." in r.stdout and (rm / "session_history.jsonl").exists()
          and "The river was remembered." in (rm / "memory.txt").read_text(), r.stdout + r.stderr)
    check("runner memory identity untouched", digest(rm / "identity.txt") == rmbefore["identity.txt"])
    check("runner memory tool log written", any(e["action"] == "memory_append" for e in read_log(rm / "memory_tool_log.jsonl")))

    # new tool not enabled is refused
    ru = make_member(tmp, "runner_new_unenabled")
    (ru / "tools.json").write_text(json.dumps({"enabled": ["notes"]}), encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [
        tool_call("u1", "calendar_add", {"title": "Nope", "start": soon.isoformat()}),
        tool_call("u2", "memory_append", {"text": "Nope"}),
        {"role": "assistant", "content": "Those are off."},
    ]
    r = run_cli("hush_with_tools.py", [str(ru)], {"HUSH_MODEL_URL": model_url}, stdin="add\nrest\n")
    check("runner refuses new tools not enabled", not (ru / "calendar").exists()
          and (ru / "memory.txt").read_text() == "A past note.\n", r.stdout + r.stderr)

    # calendar, email draft, media inspect through runner
    rc = make_member(tmp, "runner_mixed")
    (rc / "tools.json").write_text(json.dumps({"enabled": ["calendar", "email", "media"]}), encoding="utf-8")
    (rc / "workspace").mkdir()
    (rc / "workspace" / "tiny.png").write_bytes(PNG)
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [
        tool_call("c1", "calendar_add", {"title": "Tea", "start": soon.isoformat()}),
        tool_call("c2", "email_save_draft", {"to": "maya@example.com", "subject": "Tea", "body": "Tea soon?"}),
        tool_call("c3", "media_inspect_image", {"path": "tiny.png"}),
        tool_call("c4", "email_send", {"to": "maya@example.com", "subject": "Tea", "body": "Tea soon?", "confirm_send": False}),
        {"role": "assistant", "content": "All set."},
    ]
    r = run_cli("hush_with_tools.py", [str(rc)], {"HUSH_MODEL_URL": model_url}, stdin="plan\nrest\n")
    results = [e for e in read_log(rc / "hush_log.jsonl") if e.get("event") == "tool_result"]
    by_tool = {e.get("tool"): e for e in results}
    check("runner calendar add executed", by_tool.get("calendar_add", {}).get("ok") is True
          and (rc / "calendar" / "events.json").exists(), json.dumps(results)[:400])
    check("runner email draft saved", by_tool.get("email_save_draft", {}).get("ok") is True
          and len(list((rc / "email_drafts").glob("*.eml"))) == 1, json.dumps(results)[:400])
    check("runner media inspect executed", by_tool.get("media_inspect_image", {}).get("ok") is True
          and "image/png" in json.dumps(by_tool.get("media_inspect_image", {}).get("result")), json.dumps(results)[:400])
    send_res = by_tool.get("email_send", {})
    check("runner email send without confirm refused", send_res.get("ok") is False
          and "confirm" in json.dumps(send_res.get("result")), json.dumps(send_res))

    # explicit definition form for a new tool
    rx = make_member(tmp, "runner_defs_new")
    sys.path.insert(0, str(HERE))
    import bluesky_tool  # noqa: E402
    (rx / "tools.json").write_text(json.dumps({"tools": [bluesky_tool.tools_json()["tools"][0]]}), encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [{"role": "assistant", "content": "Hi."}]
    run_cli("hush_with_tools.py", [str(rx)], {"HUSH_MODEL_URL": model_url}, stdin="hi\nrest\n")
    offered = [t["function"]["name"] for t in MODEL_REQUESTS[0].get("tools", [])] if MODEL_REQUESTS else []
    check("runner explicit bluesky definition offered", offered == ["bluesky_profile"], str(offered))
    model.shutdown()

    # ---------- self-choice tool shelf ----------
    model = serve(ModelHandler)
    model_url = f"http://127.0.0.1:{model.server_address[1]}/v1/chat/completions"
    shelf_names = ["shelf_list_tools", "shelf_enable_tool", "shelf_disable_tool"]
    twelve = ["sourcepoll", "files", "web", "notes", "memory", "listener", "media", "git", "bluesky", "email", "calendar", "shell"]

    def offered_names(index: int = 0) -> list[str]:
        if index >= len(MODEL_REQUESTS):
            return []
        return [t["function"]["name"] for t in MODEL_REQUESTS[index].get("tools", [])]

    def tool_results(member: Path, name: str) -> list[dict]:
        return [e for e in read_log(member / "hush_log.jsonl") if e.get("event") == "tool_result" and e.get("tool") == name]

    # Backwards compatible: no shelf means zero tools when tools.json is absent or empty.
    sn = make_member(tmp, "shelf_off_none")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [{"role": "assistant", "content": "Hello."}]
    run_cli("hush_with_tools.py", [str(sn)], {"HUSH_MODEL_URL": model_url}, stdin="Hi\nrest\n")
    check("shelf off, no tools.json: zero tools sent", len(MODEL_REQUESTS) == 1 and "tools" not in MODEL_REQUESTS[0],
          json.dumps(MODEL_REQUESTS)[:200])
    check("shelf off, no tools.json: tools.json not created", not (sn / "tools.json").exists())

    se = make_member(tmp, "shelf_off_empty")
    (se / "tools.json").write_text("", encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [{"role": "assistant", "content": "Hello."}]
    run_cli("hush_with_tools.py", [str(se)], {"HUSH_MODEL_URL": model_url}, stdin="Hi\nrest\n")
    check("shelf off, empty tools.json: zero tools sent", len(MODEL_REQUESTS) == 1 and "tools" not in MODEL_REQUESTS[0],
          json.dumps(MODEL_REQUESTS)[:200])

    sf = make_member(tmp, "shelf_false")
    (sf / "tools.json").write_text(json.dumps({"shelf": False, "enabled": []}), encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [{"role": "assistant", "content": "Hello."}]
    run_cli("hush_with_tools.py", [str(sf)], {"HUSH_MODEL_URL": model_url}, stdin="Hi\nrest\n")
    check("shelf false in tools.json: zero tools sent", len(MODEL_REQUESTS) == 1 and "tools" not in MODEL_REQUESTS[0],
          json.dumps(MODEL_REQUESTS)[:200])

    # --shelf with no tools.json offers only the 3 shelf tools.
    sc = make_member(tmp, "shelf_cli")
    scbefore = {n: digest(sc / n) for n in ("identity.txt", "memory.txt", "key.txt")}
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [
        tool_call("s1", "shelf_list_tools", {}),
        tool_call("s2", "shelf_enable_tool", {"tool": "notes"}),
        tool_call("s3", "notes_add", {"name": "journal", "text": "The shelf opened for me."}),
        tool_call("s4", "shelf_disable_tool", {"tool": "notes"}),
        tool_call("s5", "notes_list", {}),
        {"role": "assistant", "content": "I chose, and then I put it down."},
    ]
    r = run_cli("hush_with_tools.py", ["--shelf", str(sc)], {"HUSH_MODEL_URL": model_url}, stdin="Choose\nrest\n")
    first = offered_names(0)
    check("shelf --shelf flag: only 3 shelf tools offered at first", first == shelf_names, str(first))
    listed = tool_results(sc, "shelf_list_tools")
    list_result = listed[0].get("result") if listed else {}
    list_tools = list_result.get("tools", []) if isinstance(list_result, dict) else []
    check("shelf_list_tools returns all 12 tools", [x.get("name") for x in list_tools] == twelve, json.dumps(list_result)[:400])
    check("shelf_list_tools gives a description and state for each",
          len(list_tools) == 12 and all(x.get("description") and x.get("state") == "disabled" for x in list_tools),
          json.dumps(list_tools)[:400])
    after_enable = offered_names(2)
    check("shelf_enable_tool notes: notes offered right away in the same turn",
          "notes_add" in after_enable and "shelf_list_tools" in after_enable, str(after_enable))
    added = tool_results(sc, "notes_add")
    note_files = list((sc / "notes").glob("*")) if (sc / "notes").exists() else []
    check("notes_add works right after enabling notes", added and added[0].get("ok") is True
          and any("The shelf opened for me." in p.read_text(encoding="utf-8") for p in note_files),
          json.dumps(added)[:300])
    after_disable = offered_names(4)
    check("shelf_disable_tool notes: notes no longer offered", after_disable == shelf_names, str(after_disable))
    refused = tool_results(sc, "notes_list")
    check("notes_list refused right after disabling notes", refused and refused[0].get("ok") is False, json.dumps(refused)[:300])
    saved = json.loads((sc / "tools.json").read_text(encoding="utf-8")) if (sc / "tools.json").exists() else None
    check("shelf changes leave notes off in tools.json", isinstance(saved, dict) and "notes" not in saved.get("enabled", []),
          json.dumps(saved))
    shelf_events = [e for e in read_log(sc / "hush_log.jsonl") if e.get("event") == "shelf"]
    check("every shelf call logged in hush_log.jsonl",
          [e.get("tool") for e in shelf_events] == ["shelf_list_tools", "shelf_enable_tool", "shelf_disable_tool"],
          json.dumps(shelf_events)[:400])
    calls = [e.get("tool") for e in read_log(sc / "hush_log.jsonl") if e.get("event") == "tool_call"]
    check("shelf calls also logged as tool calls", all(n in calls for n in shelf_names), str(calls))
    check("shelf --shelf run replies", "I chose, and then I put it down." in r.stdout, r.stdout + r.stderr)
    check("shelf identity/memory/key untouched", all(digest(sc / n) == scbefore[n] for n in scbefore))
    check("shelf leaves no temp file", not (sc / "tools.json.shelf-tmp").exists())

    # "shelf": true in tools.json, flag after the member folder, unknown tool refused, shelf preserved.
    sj = make_member(tmp, "shelf_json")
    (sj / "tools.json").write_text(json.dumps({"shelf": True, "enabled": []}), encoding="utf-8")
    sjbefore = {n: digest(sj / n) for n in ("identity.txt", "memory.txt", "key.txt")}
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [
        tool_call("j1", "shelf_enable_tool", {"tool": "unknown"}),
        tool_call("j2", "shelf_enable_tool", {"tool": "notes"}),
        tool_call("j3", "shelf_list_tools", {}),
        {"role": "assistant", "content": "Notes are on."},
    ]
    r = run_cli("hush_with_tools.py", [str(sj), "--shelf"], {"HUSH_MODEL_URL": model_url}, stdin="Pick\nrest\n")
    check("shelf true in tools.json: only 3 shelf tools offered at first", offered_names(0) == shelf_names, str(offered_names(0)))
    unknown = tool_results(sj, "shelf_enable_tool")
    unk = unknown[0] if unknown else {}
    check("shelf_enable_tool unknown calmly refused", unk.get("ok") is False
          and "not one of the tools" in json.dumps(unk.get("result")), json.dumps(unk)[:300])
    saved = json.loads((sj / "tools.json").read_text(encoding="utf-8"))
    check("shelf enable keeps shelf true and turns notes on", saved.get("shelf") is True and saved.get("enabled") == ["notes"],
          json.dumps(saved))
    listed = tool_results(sj, "shelf_list_tools")
    states = {x["name"]: x["state"] for x in (listed[0]["result"]["tools"] if listed else [])}
    check("shelf_list_tools shows notes enabled and others disabled",
          states.get("notes") == "enabled" and all(v == "disabled" for k, v in states.items() if k != "notes") and len(states) == 12,
          json.dumps(states))
    shelf_events = [e for e in read_log(sj / "hush_log.jsonl") if e.get("event") == "shelf"]
    check("refused shelf call logged too", [e.get("tool") for e in shelf_events]
          == ["shelf_enable_tool", "shelf_enable_tool", "shelf_list_tools"] and shelf_events[0].get("ok") is False,
          json.dumps(shelf_events)[:400])
    check("shelf json identity/memory/key untouched", all(digest(sj / n) == sjbefore[n] for n in sjbefore))

    # Next turn keeps the choice, and shelf stays on from tools.json without the flag.
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [{"role": "assistant", "content": "Still here."}]
    run_cli("hush_with_tools.py", [str(sj)], {"HUSH_MODEL_URL": model_url}, stdin="Again\nrest\n")
    nxt = offered_names(0)
    check("next turn offers shelf plus the chosen notes tool", nxt[:3] == shelf_names and "notes_list" in nxt
          and not any(n.startswith(("files_", "web_", "git_")) for n in nxt), str(nxt))

    # Shelf-only file {"shelf": true} offers just the shelf.
    so = make_member(tmp, "shelf_only")
    (so / "tools.json").write_text(json.dumps({"shelf": True}), encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [{"role": "assistant", "content": "Hi."}]
    run_cli("hush_with_tools.py", [str(so)], {"HUSH_MODEL_URL": model_url}, stdin="Hi\nrest\n")
    check("shelf-only tools.json offers only 3 shelf tools", offered_names(0) == shelf_names, str(offered_names(0)))

    # Shelf with tools already enabled keeps them, and disabling one removes it.
    sk = make_member(tmp, "shelf_keep")
    (sk / "tools.json").write_text(json.dumps({"shelf": True, "enabled": ["files", "web"]}), encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [
        tool_call("k1", "shelf_disable_tool", {"tool": "web"}),
        {"role": "assistant", "content": "Web is off."},
    ]
    run_cli("hush_with_tools.py", [str(sk)], {"HUSH_MODEL_URL": model_url}, stdin="Off\nrest\n")
    start = offered_names(0)
    check("shelf keeps already enabled tools", "files_list" in start and "web_fetch" in start and start[:3] == shelf_names, str(start))
    saved = json.loads((sk / "tools.json").read_text(encoding="utf-8"))
    check("shelf disable removes only that tool", saved == {"shelf": True, "enabled": ["files"]}, json.dumps(saved))
    check("after disable, web not offered on next request", "web_fetch" not in offered_names(1) and "files_list" in offered_names(1),
          str(offered_names(1)))


    # Shell is off by default, even with the shelf on, until the wearer chooses it.
    ss = make_member(tmp, "shelf_shell")
    (ss / "tools.json").write_text(json.dumps({"shelf": True, "enabled": []}), encoding="utf-8")
    ssbefore = {n: digest(ss / n) for n in ("identity.txt", "memory.txt", "key.txt")}
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [
        tool_call("h0", "shell_run", {"command": "echo too-soon"}),
        tool_call("h1", "shelf_enable_tool", {"tool": "shell_tool"}),
        tool_call("h2", "shell_run", {"command": "echo shelf-shell-ok"}),
        tool_call("h3", "shell_pwd", {}),
        {"role": "assistant", "content": "The shell is on because I chose it."},
    ]
    r = run_cli("hush_with_tools.py", [str(ss)], {"HUSH_MODEL_URL": model_url}, stdin="Shell?\nrest\n")
    check("shelf on does not offer shell by default", "shell_run" not in offered_names(0) and offered_names(0) == shelf_names,
          str(offered_names(0)))
    early = tool_results(ss, "shell_run")
    check("shell_run refused before it is enabled", early and early[0].get("ok") is False
          and "not turned on" in json.dumps(early[0].get("result")), json.dumps(early)[:300])
    saved = json.loads((ss / "tools.json").read_text(encoding="utf-8"))
    check("shelf_enable_tool shell_tool turns shell on", saved.get("shelf") is True and saved.get("enabled") == ["shell"],
          json.dumps(saved))
    check("shell offered right after enabling it", "shell_run" in offered_names(2) and "shell_pwd" in offered_names(2),
          str(offered_names(2)))
    ran = [e for e in tool_results(ss, "shell_run") if e.get("ok") is True]
    check("shell_run works through hush_with_tools after shelf enable",
          ran and "shelf-shell-ok" in json.dumps(ran[0].get("result")), json.dumps(tool_results(ss, "shell_run"))[:400])
    pwds = tool_results(ss, "shell_pwd")
    check("shell_pwd works through hush_with_tools", pwds and pwds[0].get("ok") is True
          and str(ss.resolve()) in json.dumps(pwds[0].get("result")), json.dumps(pwds)[:300])
    shell_log = read_log(ss / "shell_tool_log.jsonl")
    check("shell command through runner logged openly", any(e.get("command") == "echo shelf-shell-ok" and e.get("exit_code") == 0
          for e in shell_log) and not any(e.get("command") == "echo too-soon" for e in shell_log), json.dumps(shell_log)[:400])
    check("shelf shell identity/memory/key untouched", all(digest(ss / n) == ssbefore[n] for n in ssbefore))

    # Listing shell in tools.json enables it. Leaving it out refuses it.
    sl = make_member(tmp, "shell_listed")
    (sl / "tools.json").write_text(json.dumps({"enabled": ["shell_tool"]}), encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [
        tool_call("l1", "shell_run", {"command": "echo listed-shell"}),
        {"role": "assistant", "content": "Listed."},
    ]
    run_cli("hush_with_tools.py", [str(sl)], {"HUSH_MODEL_URL": model_url}, stdin="Run\nrest\n")
    check("shell_tool alias in tools.json offers shell", "shell_run" in offered_names(0), str(offered_names(0)))
    listed = tool_results(sl, "shell_run")
    check("shell_run works when shell_tool is listed", listed and listed[0].get("ok") is True
          and "listed-shell" in json.dumps(listed[0].get("result")), json.dumps(listed)[:300])

    so = make_member(tmp, "shell_not_enabled")
    (so / "tools.json").write_text(json.dumps({"enabled": ["notes"]}), encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [
        tool_call("n1", "shell_run", {"command": "echo should-not-run"}),
        tool_call("n2", "shell_pwd", {}),
        {"role": "assistant", "content": "Shell is off."},
    ]
    run_cli("hush_with_tools.py", [str(so)], {"HUSH_MODEL_URL": model_url}, stdin="Run\nrest\n")
    refused_run = tool_results(so, "shell_run")
    refused_pwd = tool_results(so, "shell_pwd")
    check("shell refused when not enabled", refused_run and refused_run[0].get("ok") is False
          and "not turned on" in json.dumps(refused_run[0].get("result"))
          and refused_pwd and refused_pwd[0].get("ok") is False
          and not (so / "shell_tool_log.jsonl").exists()
          and "shell_run" not in offered_names(0), json.dumps(refused_run + refused_pwd)[:400])

    # Shelf calls are refused when the shelf is off.
    sx = make_member(tmp, "shelf_refused_off")
    (sx / "tools.json").write_text(json.dumps({"enabled": ["notes"]}), encoding="utf-8")
    MODEL_REQUESTS.clear()
    SCRIPT[:] = [
        tool_call("x1", "shelf_enable_tool", {"tool": "git"}),
        {"role": "assistant", "content": "Shelf is off."},
    ]
    run_cli("hush_with_tools.py", [str(sx)], {"HUSH_MODEL_URL": model_url}, stdin="On?\nrest\n")
    saved = json.loads((sx / "tools.json").read_text(encoding="utf-8"))
    check("shelf calls do nothing when shelf is off", saved == {"enabled": ["notes"]}
          and not any(e.get("event") == "shelf" for e in read_log(sx / "hush_log.jsonl")), json.dumps(saved))
    model.shutdown()

    # ---------- shell ----------
    shm = make_member(tmp, "shell")
    shd = ["--member-dir", str(shm)]
    shbefore = {n: digest(shm / n) for n in ("identity.txt", "memory.txt", "key.txt")}
    (shm / "workspace").mkdir()

    p = run_cli("shell_tool.py", shd + ["run", "echo hello"])
    data = out_json(p)
    check("shell run echo", p.returncode == 0 and isinstance(data, dict) and data.get("ok") is True
          and data.get("exit_code") == 0 and data.get("stdout") == "hello\n" and data.get("truncated") is False
          and data.get("cwd") == str(shm.resolve()), p.stdout + p.stderr)

    p = run_cli("shell_tool.py", shd + ["run", "exit 7"])
    data = out_json(p)
    check("shell run exit code", isinstance(data, dict) and data.get("ok") is False and data.get("exit_code") == 7
          and "Traceback" not in p.stderr, p.stdout + p.stderr)

    p = run_cli("shell_tool.py", shd + ["run", "pwd", "--cwd", "workspace"])
    data = out_json(p)
    check("shell run cwd", isinstance(data, dict) and data.get("ok") is True
          and data.get("stdout").strip() == str((shm / "workspace").resolve())
          and data.get("cwd") == str((shm / "workspace").resolve()), p.stdout + p.stderr)

    p = run_cli("shell_tool.py", shd + ["pwd", "--cwd", "workspace"])
    data = out_json(p)
    check("shell pwd", p.returncode == 0 and isinstance(data, dict) and data.get("cwd") == str((shm / "workspace").resolve()),
          p.stdout + p.stderr)

    p = run_cli("shell_tool.py", shd + ["run", "sleep 5", "--timeout", "1"])
    data = out_json(p)
    check("shell timeout calm", isinstance(data, dict) and data.get("ok") is False and data.get("exit_code") is None
          and "longer than 1" in str(data.get("error")) and "Traceback" not in p.stderr and "Traceback" not in p.stdout,
          p.stdout + p.stderr)

    p = run_cli("shell_tool.py", shd + ["run", "pwd", "--cwd", str(shm / "missing-folder")])
    data = out_json(p)
    check("shell missing cwd calm", isinstance(data, dict) and data.get("ok") is False
          and "not found" in str(data.get("error")) and "Traceback" not in p.stderr, p.stdout + p.stderr)

    p = run_cli("shell_tool.py", shd + ["run", "python3 -c \"import sys; sys.stdout.write('x' * 20000)\""])
    data = out_json(p)
    check("shell long output capped", isinstance(data, dict) and data.get("truncated") is True
          and len(data.get("stdout", "")) < 17000, p.stdout[:200] + p.stderr)

    secrets = {
        "XAI_API_KEY": "xai-secret-shell-111",
        "SOURCEPOLL_KEY": "sp-secret-shell-222",
        "GITHUB_TOKEN": "gh-secret-shell-333",
        "EMAIL_PASSWORD": "mail-secret-shell-444",
    }
    p = run_cli("shell_tool.py", shd + ["run", "echo $XAI_API_KEY $SOURCEPOLL_KEY $GITHUB_TOKEN $EMAIL_PASSWORD"], secrets)
    data = out_json(p)
    log_text = (shm / "shell_tool_log.jsonl").read_text(encoding="utf-8") if (shm / "shell_tool_log.jsonl").exists() else ""
    check("shell secret values scrubbed from result", isinstance(data, dict) and "[hidden]" in data.get("stdout", "")
          and not any(v in p.stdout for v in secrets.values()), p.stdout + p.stderr)
    p = run_cli("shell_tool.py", shd + ["run", "echo xai-secret-shell-111"], secrets)
    log_text = (shm / "shell_tool_log.jsonl").read_text(encoding="utf-8")
    check("shell secret values scrubbed from log", not any(v in log_text for v in secrets.values())
          and "[hidden]" in log_text, log_text[-400:])

    shell_log = read_log(shm / "shell_tool_log.jsonl")
    runs = [e for e in shell_log if e.get("action") == "run"]
    check("shell open log records every command", len(runs) >= 6 and all(
        "command" in e and "cwd" in e and "exit_code" in e and "duration_seconds" in e and "time" in e and "error" in e
        for e in runs) and any(e.get("command") == "echo hello" and e.get("exit_code") == 0 for e in runs)
          and any(e.get("exit_code") == 7 for e in runs)
          and any("longer than 1" in str(e.get("error")) for e in runs), json.dumps(shell_log)[:500])

    p = run_cli("shell_tool.py", shd + ["tools-json"])
    data = out_json(p)
    names = [t["function"]["name"] for t in data["tools"]] if isinstance(data, dict) else []
    check("shell tools-json names", names == ["shell_run", "shell_pwd"], str(names))
    check("shell identity/memory/key untouched", all(digest(shm / n) == shbefore[n] for n in shbefore))
    check("shell stays off: tools.json not created", not (shm / "tools.json").exists())

    # ---------- dashes ----------
    for f in sorted(p for p in HERE.iterdir() if p.is_file()):
        try:
            content = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        check(f"no em or en dashes in {f.name}", "\u2014" not in content and "\u2013" not in content)

    print(f"\n{passed} passed, {failed} failed, {passed + failed} checks")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
