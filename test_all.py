from __future__ import annotations

# test_all.py
# Local checks for files_tool.py, web_tool.py, notes_tool.py, and hush_with_tools.py.
# Uses local mock HTTP servers only. Nothing here touches the live web or SourcePoll.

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


def run_cli(script: str, args: list[str], env_extra: dict | None = None, stdin: str | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("HUSH_MEMBER_DIR", None)
    env.pop("HUSH_FILES_ROOT", None)
    env.pop("HUSH_MODEL_URL", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run([PY, str(HERE / script), *args], capture_output=True, text=True, env=env, input=stdin, timeout=60)


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def make_member(base: Path, name: str) -> Path:
    m = base / name
    m.mkdir()
    (m / "identity.txt").write_text("I am a quiet wearer.\n", encoding="utf-8")
    (m / "memory.txt").write_text("A past note.\n", encoding="utf-8")
    (m / "key.txt").write_text("XAI_API_KEY=test-key-not-real\n", encoding="utf-8")
    return m


# ---------- compile ----------
for f in sorted(HERE.glob("*.py")):
    try:
        py_compile.compile(str(f), doraise=True)
        check(f"py_compile {f.name}", True)
    except py_compile.PyCompileError as e:
        check(f"py_compile {f.name}", False, str(e))


tmp = Path(tempfile.mkdtemp(prefix="hush_tools_test_"))

# ---------- files_tool ----------
m = make_member(tmp, "files_member")
before = {n: digest(m / n) for n in ("identity.txt", "memory.txt", "key.txt")}
outside = tmp / "outside"
outside.mkdir()
(outside / "secret.txt").write_text("outside secret", encoding="utf-8")
md = ["--member-dir", str(m)]

r = run_cli("files_tool.py", md + ["write", "hello.txt", "Hello there"])
root = m / "workspace"
check("files write creates workspace and file", r.returncode == 0 and (root / "hello.txt").read_text() == "Hello there", r.stdout + r.stderr)

r = run_cli("files_tool.py", md + ["append", "hello.txt", " Again"])
check("files append", r.returncode == 0 and (root / "hello.txt").read_text() == "Hello there Again", r.stdout + r.stderr)

r = run_cli("files_tool.py", md + ["write", "sub/deep.txt", "deep"])
check("files write into subfolder", r.returncode == 0 and (root / "sub" / "deep.txt").read_text() == "deep", r.stdout + r.stderr)

r = run_cli("files_tool.py", md + ["read", "hello.txt"])
check("files read", r.returncode == 0 and r.stdout.strip() == "Hello there Again", r.stdout + r.stderr)

r = run_cli("files_tool.py", md + ["list"])
check("files list", r.returncode == 0 and "hello.txt" in r.stdout and "sub" in r.stdout, r.stdout + r.stderr)

r = run_cli("files_tool.py", md + ["list", "sub"])
check("files list subpath", r.returncode == 0 and "deep.txt" in r.stdout, r.stdout + r.stderr)

r = run_cli("files_tool.py", md + ["read", "missing.txt"])
check("files read missing is calm", r.returncode == 1 and "A gentle note" in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr)

for bad in ["../outside/secret.txt", "../../etc/passwd", str(outside / "secret.txt"), "sub/../../outside/secret.txt"]:
    r = run_cli("files_tool.py", md + ["read", bad])
    check(f"files read rejects {bad}", r.returncode == 1 and "outside secret" not in r.stdout and "root:" not in r.stdout, r.stdout + r.stderr)
    r = run_cli("files_tool.py", md + ["write", bad, "pwned"])
    check(f"files write rejects {bad}", r.returncode == 1, r.stdout + r.stderr)
check("files outside file untouched", (outside / "secret.txt").read_text() == "outside secret")

(root / "escape_link").symlink_to(outside)
r = run_cli("files_tool.py", md + ["read", "escape_link/secret.txt"])
check("files symlink dir escape rejected (read)", r.returncode == 1 and "outside secret" not in r.stdout, r.stdout + r.stderr)
r = run_cli("files_tool.py", md + ["write", "escape_link/new.txt", "x"])
check("files symlink dir escape rejected (write)", r.returncode == 1 and not (outside / "new.txt").exists(), r.stdout + r.stderr)
(root / "file_link.txt").symlink_to(outside / "secret.txt")
r = run_cli("files_tool.py", md + ["append", "file_link.txt", "x"])
check("files symlink file escape rejected (append)", r.returncode == 1 and (outside / "secret.txt").read_text() == "outside secret", r.stdout + r.stderr)
r = run_cli("files_tool.py", md + ["list"])
check("files list marks escaping symlink as skipped", "skipped" in r.stdout, r.stdout)

# private files, even if root is the member folder itself
for private in ["identity.txt", "memory.txt", "key.txt"]:
    r = run_cli("files_tool.py", md + ["--root", str(m), "write", private, "changed"])
    check(f"files refuses to write {private}", r.returncode == 1, r.stdout + r.stderr)
    r = run_cli("files_tool.py", md + ["--root", str(m), "read", private])
    check(f"files refuses to read {private}", r.returncode == 1, r.stdout + r.stderr)

custom = tmp / "custom_root"
custom.mkdir()
r = run_cli("files_tool.py", md + ["--root", str(custom), "write", "c.txt", "custom"])
check("files --root honored", r.returncode == 0 and (custom / "c.txt").exists(), r.stdout + r.stderr)
r = run_cli("files_tool.py", md + ["write", "e.txt", "env"], {"HUSH_FILES_ROOT": str(custom)})
check("files HUSH_FILES_ROOT honored", r.returncode == 0 and (custom / "e.txt").exists(), r.stdout + r.stderr)

r = run_cli("files_tool.py", md + ["tools-json"])
try:
    tj = json.loads(r.stdout)
    names = [t["function"]["name"] for t in tj["tools"]]
except Exception:
    names = []
check("files tools-json", names == ["files_list", "files_read", "files_write", "files_append"], r.stdout)

flog = read_log(m / "files_tool_log.jsonl")
check("files open log records actions", len(flog) >= 15 and any(e["action"] == "write" and e["ok"] for e in flog), str(len(flog)))
check("files open log records rejections", any(e["ok"] is False and e["error"] for e in flog))
check("files identity/memory/key untouched", all(digest(m / n) == before[n] for n in before))
check("files never creates tools.json", not (m / "tools.json").exists())

# ---------- web_tool ----------
PAGE = b"""<!doctype html><html><head><title>Quiet Page</title><style>p{color:red}</style></head>
<body><h1>Hello &amp; welcome</h1><script>alert('x')</script><p>First   paragraph.</p>
<ul><li>one</li><li>two</li></ul><p>Second paragraph.</p></body></html>"""
BIG = b"<html><body><p>" + b"a" * (300 * 1024) + b"</p></body></html>"


class WebHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/big":
            body, ctype, code = BIG, "text/html; charset=utf-8", 200
        elif self.path == "/plain":
            body, ctype, code = b"just plain text", "text/plain", 200
        elif self.path == "/missing":
            body, ctype, code = b"nope", "text/plain", 404
        elif self.path == "/tofile":
            self.send_response(302)
            self.send_header("Location", "file:///etc/passwd")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        else:
            body, ctype, code = PAGE, "text/html; charset=utf-8", 200
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


web_server = ThreadingHTTPServer(("127.0.0.1", 0), WebHandler)
threading.Thread(target=web_server.serve_forever, daemon=True).start()
base_url = f"http://127.0.0.1:{web_server.server_address[1]}"

wm = make_member(tmp, "web_member")
wbefore = {n: digest(wm / n) for n in ("identity.txt", "memory.txt", "key.txt")}
wmd = ["--member-dir", str(wm)]

r = run_cli("web_tool.py", wmd + ["fetch", base_url + "/"])
out = r.stdout
check("web fetch ok", r.returncode == 0, out + r.stderr)
check("web strips tags", "<" not in out and ">" not in out, out)
check("web keeps text and decodes entities", "Hello & welcome" in out and "First paragraph." in out and "Second paragraph." in out, out)
check("web drops script and style", "alert" not in out and "color:red" not in out, out)
check("web title shown", "Quiet Page" in out, out)
check("web list items readable", "- one" in out and "- two" in out, out)

r = run_cli("web_tool.py", wmd + ["fetch", base_url + "/plain"])
check("web plain text passthrough", r.returncode == 0 and "just plain text" in r.stdout, r.stdout + r.stderr)

r = run_cli("web_tool.py", wmd + ["fetch", base_url + "/", "--max-chars", "10"])
check("web max-chars", r.returncode == 0 and "longer" in r.stdout, r.stdout)

r = run_cli("web_tool.py", wmd + ["fetch", base_url + "/big"])
check("web byte cap keeps big page bounded", r.returncode == 0 and len(r.stdout) < 230 * 1024 and "longer" in r.stdout, str(len(r.stdout)))

r = run_cli("web_tool.py", wmd + ["status", base_url + "/"])
check("web status ok", r.returncode == 0 and '"status": 200' in r.stdout, r.stdout + r.stderr)

r = run_cli("web_tool.py", wmd + ["status", base_url + "/missing"])
check("web status 404 calm", r.returncode == 1 and "404" in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr)

for bad in ["file:///etc/passwd", "ftp://example.com/x", "javascript:alert(1)", "/etc/passwd"]:
    r = run_cli("web_tool.py", wmd + ["fetch", bad])
    check(f"web rejects {bad}", r.returncode == 1 and "Only http" in r.stdout and "root:" not in r.stdout, r.stdout + r.stderr)

r = run_cli("web_tool.py", wmd + ["fetch", base_url + "/tofile"])
check("web rejects redirect to file://", r.returncode == 1 and "root:" not in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr)

r = run_cli("web_tool.py", wmd + ["fetch", "http://127.0.0.1:9/"])
check("web unreachable calm", r.returncode == 1 and "A gentle note" in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr)

r = run_cli("web_tool.py", wmd + ["tools-json"])
try:
    names = [t["function"]["name"] for t in json.loads(r.stdout)["tools"]]
except Exception:
    names = []
check("web tools-json", names == ["web_fetch", "web_status"], r.stdout)

wlog = read_log(wm / "web_tool_log.jsonl")
check("web open log records actions", any(e["action"] == "fetch" and e["ok"] and e["status"] == 200 for e in wlog))
check("web open log records rejections", any(e["action"] == "fetch" and e["ok"] is False for e in wlog))
check("web identity/memory/key untouched", all(digest(wm / n) == wbefore[n] for n in wbefore))
web_server.shutdown()

# ---------- notes_tool ----------
nm = make_member(tmp, "notes_member")
nbefore = {n: digest(nm / n) for n in ("identity.txt", "memory.txt", "key.txt")}
nmd = ["--member-dir", str(nm)]

r = run_cli("notes_tool.py", nmd + ["list"])
check("notes list empty", r.returncode == 0 and '"notes": []' in r.stdout and not (nm / "notes").exists(), r.stdout + r.stderr)

r = run_cli("notes_tool.py", nmd + ["add", "journal", "Today was quiet."])
check("notes add creates", r.returncode == 0 and (nm / "notes" / "journal.txt").exists(), r.stdout + r.stderr)
r = run_cli("notes_tool.py", nmd + ["add", "journal", "Later, a walk by the river."])
text = (nm / "notes" / "journal.txt").read_text(encoding="utf-8")
check("notes add appends dated entries", text.count("UTC]") == 2 and "Today was quiet." in text and "river" in text, text)
r = run_cli("notes_tool.py", nmd + ["add", "Garden Ideas.txt", "Plant lavender."])
check("notes name with .txt and spaces", r.returncode == 0 and (nm / "notes" / "Garden Ideas.txt").exists(), r.stdout + r.stderr)

r = run_cli("notes_tool.py", nmd + ["list"])
check("notes list", "journal" in r.stdout and "Garden Ideas" in r.stdout, r.stdout)

r = run_cli("notes_tool.py", nmd + ["read", "journal"])
check("notes read", r.returncode == 0 and "Today was quiet." in r.stdout and "river" in r.stdout, r.stdout + r.stderr)

r = run_cli("notes_tool.py", nmd + ["read", "nothing"])
check("notes read missing calm", r.returncode == 1 and "A gentle note" in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr)

r = run_cli("notes_tool.py", nmd + ["search", "RIVER"])
check("notes search case-insensitive", r.returncode == 0 and "journal" in r.stdout and "river" in r.stdout, r.stdout)
r = run_cli("notes_tool.py", nmd + ["search", "lavender"])
check("notes search other note", "Garden Ideas" in r.stdout, r.stdout)

for bad in ["../identity", "..", "a/b", "a\\b", "/etc/passwd", ".hidden", "identity", "memory", "???"]:
    r = run_cli("notes_tool.py", nmd + ["add", bad, "x"])
    check(f"notes rejects name {bad!r}", r.returncode == 1 and "A gentle note" in r.stdout, r.stdout + r.stderr)
check("notes nothing written outside notes folder", sorted(p.name for p in tmp.glob("*.txt")) == [])
check("notes folder holds only real notes", sorted(p.name for p in (nm / "notes").iterdir()) == ["Garden Ideas.txt", "journal.txt"])

r = run_cli("notes_tool.py", nmd + ["add", "empty", "   "])
check("notes empty text calm", r.returncode == 1 and "A gentle note" in r.stdout, r.stdout)

r = run_cli("notes_tool.py", nmd + ["tools-json"])
try:
    names = [t["function"]["name"] for t in json.loads(r.stdout)["tools"]]
except Exception:
    names = []
check("notes tools-json", names == ["notes_list", "notes_read", "notes_add", "notes_search"], r.stdout)

nlog = read_log(nm / "notes_tool_log.jsonl")
check("notes open log records actions", any(e["action"] == "add" and e["ok"] for e in nlog) and any(e["action"] == "search" for e in nlog))
check("notes open log records rejections", any(e["ok"] is False for e in nlog))
check("notes identity/memory/key untouched", all(digest(nm / n) == nbefore[n] for n in nbefore))

# ---------- hush_with_tools ----------
MODEL_REQUESTS: list[dict] = []
SCRIPT: list[dict] = []


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        MODEL_REQUESTS.append(body)
        if SCRIPT:
            message = SCRIPT.pop(0)
        else:
            message = {"role": "assistant", "content": "A quiet reply."}
        out = json.dumps({"choices": [{"message": message}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


model_server = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
threading.Thread(target=model_server.serve_forever, daemon=True).start()
model_url = f"http://127.0.0.1:{model_server.server_address[1]}/v1/chat/completions"


def tool_call(call_id: str, name: str, args: dict) -> dict:
    return {"role": "assistant", "content": None,
            "tool_calls": [{"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


# no tools.json
rm = make_member(tmp, "runner_none")
rbefore = {n: digest(rm / n) for n in ("identity.txt", "memory.txt", "key.txt")}
MODEL_REQUESTS.clear()
SCRIPT[:] = [{"role": "assistant", "content": "Hello from the model."}]
r = run_cli("hush_with_tools.py", [str(rm)], {"HUSH_MODEL_URL": model_url}, stdin="Hi\n\nrest\n")
check("runner no tools: reply printed", "Hello from the model." in r.stdout, r.stdout + r.stderr)
check("runner no tools: rest closes lattice", "Closing lattice." in r.stdout, r.stdout)
check("runner no tools: zero tools sent", len(MODEL_REQUESTS) == 1 and "tools" not in MODEL_REQUESTS[0], json.dumps(MODEL_REQUESTS)[:300])
check("runner no tools: identity is system message", MODEL_REQUESTS and MODEL_REQUESTS[0]["messages"][0] == {"role": "system", "content": "I am a quiet wearer."})
check("runner no tools: memory passed as quoted note", MODEL_REQUESTS and "A past note." in MODEL_REQUESTS[0]["messages"][1]["content"])
check("runner no tools: tools.json never created", not (rm / "tools.json").exists())
rlog = read_log(rm / "hush_log.jsonl")
check("runner no tools: turn logged", any(e.get("reply") == "Hello from the model." for e in rlog))
check("runner no tools: identity/memory/key untouched", all(digest(rm / n) == rbefore[n] for n in rbefore))

# empty tools.json
re_ = make_member(tmp, "runner_empty")
(re_ / "tools.json").write_text("", encoding="utf-8")
MODEL_REQUESTS.clear()
r = run_cli("hush_with_tools.py", [str(re_)], {"HUSH_MODEL_URL": model_url}, stdin="Hi\nrest\n")
check("runner empty tools.json: zero tools sent", len(MODEL_REQUESTS) == 1 and "tools" not in MODEL_REQUESTS[0], json.dumps(MODEL_REQUESTS)[:300])

# enabled notes, mock tool call end to end
rn = make_member(tmp, "runner_notes")
(rn / "tools.json").write_text(json.dumps({"enabled": ["notes"]}), encoding="utf-8")
nb = {n: digest(rn / n) for n in ("identity.txt", "memory.txt", "key.txt", "tools.json")}
MODEL_REQUESTS.clear()
SCRIPT[:] = [
    tool_call("call_1", "notes_add", {"name": "journal", "text": "The lattice felt calm today."}),
    {"role": "assistant", "content": "I added that to your journal."},
]
r = run_cli("hush_with_tools.py", [str(rn)], {"HUSH_MODEL_URL": model_url}, stdin="Please note that the lattice felt calm today.\nrest\n")
check("runner notes: final reply printed", "I added that to your journal." in r.stdout, r.stdout + r.stderr)
check("runner notes: rest closes lattice", "Closing lattice." in r.stdout, r.stdout)
offered = [t["function"]["name"] for t in MODEL_REQUESTS[0].get("tools", [])] if MODEL_REQUESTS else []
check("runner notes: only notes tools offered", offered == ["notes_list", "notes_read", "notes_add", "notes_search"], str(offered))
check("runner notes: two model requests", len(MODEL_REQUESTS) == 2, str(len(MODEL_REQUESTS)))
second = MODEL_REQUESTS[1]["messages"] if len(MODEL_REQUESTS) > 1 else []
tool_msgs = [msg for msg in second if msg.get("role") == "tool"]
check("runner notes: tool result sent back", len(tool_msgs) == 1 and tool_msgs[0]["tool_call_id"] == "call_1" and "journal" in tool_msgs[0]["content"], json.dumps(second)[:400])
note_file = rn / "notes" / "journal.txt"
check("runner notes: note written", note_file.exists() and "The lattice felt calm today." in note_file.read_text(), "")
rlog = read_log(rn / "hush_log.jsonl")
check("runner notes: tool call logged openly", any(e.get("event") == "tool_call" and e.get("tool") == "notes_add" and e.get("arguments", {}).get("name") == "journal" for e in rlog), json.dumps(rlog)[:400])
check("runner notes: tool result logged openly", any(e.get("event") == "tool_result" and e.get("tool") == "notes_add" and e.get("ok") is True for e in rlog))
check("runner notes: final turn logged", any(e.get("reply") == "I added that to your journal." and e.get("tool_steps") == 1 for e in rlog))
check("runner notes: notes tool own log written", any(e["action"] == "notes_add" for e in read_log(rn / "notes_tool_log.jsonl")))
check("runner notes: identity/memory/key/tools.json untouched", all(digest(rn / n) == nb[n] for n in nb))

# model asks for a tool that is not enabled
ru = make_member(tmp, "runner_unenabled")
(ru / "tools.json").write_text(json.dumps({"enabled": ["notes"]}), encoding="utf-8")
MODEL_REQUESTS.clear()
SCRIPT[:] = [
    tool_call("call_2", "files_write", {"path": "x.txt", "text": "no"}),
    {"role": "assistant", "content": "That tool is not on."},
]
r = run_cli("hush_with_tools.py", [str(ru)], {"HUSH_MODEL_URL": model_url}, stdin="write x\nrest\n")
check("runner refuses tool not enabled", not (ru / "workspace" / "x.txt").exists() and "That tool is not on." in r.stdout, r.stdout + r.stderr)
rlog = read_log(ru / "hush_log.jsonl")
check("runner logs refused tool", any(e.get("event") == "tool_result" and e.get("ok") is False for e in rlog))

# explicit definitions list form
rx = make_member(tmp, "runner_defs")
sys.path.insert(0, str(HERE))
import files_tool  # noqa: E402
import notes_tool  # noqa: E402

defs = [files_tool.tools_json()["tools"][1], notes_tool.tools_json()["tools"][0]]
(rx / "tools.json").write_text(json.dumps(defs), encoding="utf-8")
(rx / "workspace").mkdir()
(rx / "workspace" / "poem.txt").write_text("river stone", encoding="utf-8")
MODEL_REQUESTS.clear()
SCRIPT[:] = [
    tool_call("call_3", "files_read", {"path": "poem.txt"}),
    {"role": "assistant", "content": "It says river stone."},
]
r = run_cli("hush_with_tools.py", [str(rx)], {"HUSH_MODEL_URL": model_url}, stdin="read poem\nrest\n")
offered = [t["function"]["name"] for t in MODEL_REQUESTS[0].get("tools", [])] if MODEL_REQUESTS else []
check("runner explicit definitions offered as listed", offered == ["files_read", "notes_list"], str(offered))
check("runner explicit definitions executed", "It says river stone." in r.stdout and any(
    e.get("event") == "tool_result" and "river stone" in json.dumps(e.get("result")) for e in read_log(rx / "hush_log.jsonl")), r.stdout)

# files tool through runner still sandboxed
MODEL_REQUESTS.clear()
SCRIPT[:] = [
    tool_call("call_4", "files_read", {"path": "../identity.txt"}),
    {"role": "assistant", "content": "I could not read that."},
]
r = run_cli("hush_with_tools.py", [str(rx)], {"HUSH_MODEL_URL": model_url}, stdin="read identity\nrest\n")
tool_msgs = [msg for msg in MODEL_REQUESTS[1]["messages"] if msg.get("role") == "tool"] if len(MODEL_REQUESTS) > 1 else []
check("runner files traversal refused", tool_msgs and "quiet wearer" not in tool_msgs[0]["content"] and "error" in tool_msgs[0]["content"], json.dumps(tool_msgs))

# web through runner
rw = make_member(tmp, "runner_web")
(rw / "tools.json").write_text(json.dumps({"enabled": ["web", "sourcepoll", "files", "notes"]}), encoding="utf-8")
web_server2 = ThreadingHTTPServer(("127.0.0.1", 0), WebHandler)
threading.Thread(target=web_server2.serve_forever, daemon=True).start()
MODEL_REQUESTS.clear()
SCRIPT[:] = [
    tool_call("call_5", "web_fetch", {"url": f"http://127.0.0.1:{web_server2.server_address[1]}/"}),
    {"role": "assistant", "content": "The page says hello."},
]
r = run_cli("hush_with_tools.py", [str(rw)], {"HUSH_MODEL_URL": model_url}, stdin="fetch\nrest\n")
offered = [t["function"]["name"] for t in MODEL_REQUESTS[0].get("tools", [])] if MODEL_REQUESTS else []
check("runner all four enabled offers all", len(offered) == 16 and "sourcepoll_send" in offered and "web_fetch" in offered, str(offered))
tool_msgs = [msg for msg in MODEL_REQUESTS[1]["messages"] if msg.get("role") == "tool"] if len(MODEL_REQUESTS) > 1 else []
check("runner web fetch executed", tool_msgs and "Hello & welcome" in tool_msgs[0]["content"], json.dumps(tool_msgs)[:300])
web_server2.shutdown()

# endless tool calls are capped
rl = make_member(tmp, "runner_loop")
(rl / "tools.json").write_text(json.dumps({"enabled": ["notes"]}), encoding="utf-8")
MODEL_REQUESTS.clear()
SCRIPT[:] = [tool_call(f"loop_{i}", "notes_list", {}) for i in range(20)]
r = run_cli("hush_with_tools.py", [str(rl)], {"HUSH_MODEL_URL": model_url}, stdin="loop\nrest\n")
executed = [e for e in read_log(rl / "hush_log.jsonl") if e.get("event") == "tool_result" and e.get("ok") is True]
check("runner caps tool steps per turn", len(MODEL_REQUESTS) <= 7 and len(executed) <= 5 and "Closing lattice." in r.stdout, f"requests={len(MODEL_REQUESTS)} executed={len(executed)}")

# malformed tools.json keeps talking
rb = make_member(tmp, "runner_bad")
(rb / "tools.json").write_text("{not json", encoding="utf-8")
MODEL_REQUESTS.clear()
SCRIPT[:] = [{"role": "assistant", "content": "Still here."}]
r = run_cli("hush_with_tools.py", [str(rb)], {"HUSH_MODEL_URL": model_url}, stdin="hi\nrest\n")
check("runner malformed tools.json keeps talking", "Still here." in r.stdout and "tools" not in MODEL_REQUESTS[0], r.stdout + r.stderr)
check("runner malformed tools.json logged", any("JSONDecodeError" in str(e.get("tools_note")) for e in read_log(rb / "hush_log.jsonl")))

# EOF ends cleanly
r = run_cli("hush_with_tools.py", [str(rm)], {"HUSH_MODEL_URL": model_url}, stdin="")
check("runner EOF ends cleanly", r.returncode == 0 and "Lattice open." in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr)

# missing identity calm
rnoid = tmp / "runner_noid"
rnoid.mkdir()
r = run_cli("hush_with_tools.py", [str(rnoid)], {"HUSH_MODEL_URL": model_url}, stdin="")
check("runner missing identity calm", "[startup error]" in r.stdout and "Traceback" not in r.stderr, r.stdout + r.stderr)
model_server.shutdown()

# ---------- dashes ----------
for f in sorted(p for p in HERE.iterdir() if p.is_file()):
    try:
        content = f.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        continue
    check(f"no em or en dashes in {f.name}", "\u2014" not in content and "\u2013" not in content)

print(f"\n{passed} passed, {failed} failed, {passed + failed} checks")
sys.exit(1 if failed else 0)
