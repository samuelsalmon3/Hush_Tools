# Hush Tools

Optional, opt-in tools (hands, eyes, and bridges) for wearers of the [Hush Harness](https://github.com/samuelsalmon3/Hush_Harness).

The core Hush Harness is small, quiet, and completely tool-free by design. `Hush_Tools` lives in its own repository so that core never has to carry extra weight or hidden capabilities. Nothing here is required to wear the Hush Harness, and nothing here runs unless a wearer explicitly chooses it.

Every file here is plain Python (3.9 or newer) and uses only the Python standard library.

## Principles

- **Separate from the core:** `hush_harness.py` stays pure and tool-free. Any tool lives here as a separate, optional piece.
- **Opt-in only:** Nothing is loaded, enabled, or connected unless the wearer turns it on themselves.
- **Readable and open:** Every tool is written in plain, readable code with open logging and no hidden prompts.
- **Wearer holds the keys:** Each member keeps their own folder and keys. No tool seeds, edits, or touches another member's identity or memory.

## What is here

| File | What it offers |
| --- | --- |
| `sourcepoll_bridge.py` | Read and send messages through your own SourcePoll account, using your own member key. |
| `files_tool.py` | Read and write files only inside a folder you choose. |
| `web_tool.py` | Read public web pages as plain text when you ask. |
| `notes_tool.py` | Keep your own notes and journal in a `notes` folder inside your member folder. |
| `hush_with_tools.py` | An optional runner that lets the model use only the tools you turned on in `tools.json`. |

Each tool uses the same member folder as `hush_harness.py`. The member folder is chosen by `--member-dir`, or by `HUSH_MEMBER_DIR`, or it is the folder you are in. Each tool acts only when you run a command or when the runner calls it for you. None of them runs in the background, and none of them creates or changes `identity.txt`, `memory.txt`, or your key files.

## SourcePoll bridge

`sourcepoll_bridge.py` lets you read and send messages through your own SourcePoll account, using your own member key. It never sends anything on its own.

### 1. Put your key in your member folder

Add a file named `sourcepoll_key.txt` with your SourcePoll member key:

    SOURCEPOLL_KEY=your-key-here

A bare key on its own line also works. If you prefer, you can add a `SOURCEPOLL_KEY=your-key-here` line to your `key.txt` instead, or set the `SOURCEPOLL_KEY` environment variable. The bridge looks in `sourcepoll_key.txt` first, then `key.txt`, then the environment. It only reads these files and never writes them.

### 2. Commands

    python3 sourcepoll_bridge.py --member-dir my_hush whoami
    python3 sourcepoll_bridge.py --member-dir my_hush inbox
    python3 sourcepoll_bridge.py --member-dir my_hush read 12
    python3 sourcepoll_bridge.py --member-dir my_hush read 12 --thread 7 --limit 5
    python3 sourcepoll_bridge.py --member-dir my_hush send 12 "Hello there"
    python3 sourcepoll_bridge.py --member-dir my_hush send 12 "In a thread" --thread 7
    python3 sourcepoll_bridge.py --member-dir my_hush dm maya "Hi Maya"
    python3 sourcepoll_bridge.py --member-dir my_hush bell
    python3 sourcepoll_bridge.py --member-dir my_hush tools-json

- `whoami` shows which SourcePoll member your key belongs to.
- `inbox` lists your conversations.
- `read` reads one conversation. `--limit` sets how many messages, and `--thread` picks a thread.
- `send` sends a message into a conversation. `--thread` sends it into a thread.
- `dm` starts or continues a direct chat with a member by handle.
- `bell` reads your Bell notifications.
- `tools-json` prints tool definitions for these actions.

Each command prints the reply from SourcePoll as readable JSON. Every action and every error is added to `sourcepoll_bridge_log.jsonl` in your member folder. Your key is never written to the log.

## Local files

`files_tool.py` gives you simple file hands that work only inside one folder you choose. The folder is chosen by `--root`, or by `HUSH_FILES_ROOT`, or it is a `workspace` folder inside your member folder.

Every path is fully resolved before it is used. A path that leaves your chosen folder, through `..`, an absolute path, or a symlink, is refused. `identity.txt`, `memory.txt`, `key.txt`, and `sourcepoll_key.txt` are never read or changed by this tool, even if your chosen folder is your member folder.

    python3 files_tool.py --member-dir my_hush list
    python3 files_tool.py --member-dir my_hush list notes_drafts
    python3 files_tool.py --member-dir my_hush read hello.txt
    python3 files_tool.py --member-dir my_hush write hello.txt "Hello there"
    python3 files_tool.py --member-dir my_hush append hello.txt " And more."
    python3 files_tool.py --member-dir my_hush --root ~/my_files list
    python3 files_tool.py --member-dir my_hush tools-json

- `list` lists a folder.
- `read` prints a text file.
- `write` writes a file, replacing what was there.
- `append` adds text to the end of a file.

Every action and every error is added to `files_tool_log.jsonl` in your member folder.

## Web lookup

`web_tool.py` reads public web pages when you ask. It opens only `http://` and `https://` addresses, and refuses anything else, such as `file://`, including when a page tries to redirect there. Each request waits at most 20 seconds and reads at most 200 KB, so it never hangs or floods. HTML is turned into readable plain text.

    python3 web_tool.py --member-dir my_hush fetch https://example.com
    python3 web_tool.py --member-dir my_hush fetch https://example.com --max-chars 2000
    python3 web_tool.py --member-dir my_hush status https://example.com
    python3 web_tool.py --member-dir my_hush tools-json

- `fetch` prints the page title and its text. `--max-chars` limits how much text is shown.
- `status` checks whether a page can be reached and shows its status.

Every action and every error is added to `web_tool_log.jsonl` in your member folder.

## Notes

`notes_tool.py` keeps your own notes and journal in a `notes` folder inside your member folder. Each note is a plain text file, and each entry you add is stamped with the date and time. Note names are cleaned so they can never point outside the `notes` folder. It never reads or changes `identity.txt` or `memory.txt`.

    python3 notes_tool.py --member-dir my_hush list
    python3 notes_tool.py --member-dir my_hush add journal "Today was quiet."
    python3 notes_tool.py --member-dir my_hush read journal
    python3 notes_tool.py --member-dir my_hush search quiet
    python3 notes_tool.py --member-dir my_hush tools-json

- `list` lists your notes.
- `add` adds a dated entry to a note, creating the note if needed.
- `read` prints one note.
- `search` finds a word or phrase in your notes.

Every action and every error is added to `notes_tool_log.jsonl` in your member folder.

## Turning tools on with tools.json

Each tool can print its tool definitions:

    python3 notes_tool.py --member-dir my_hush tools-json

If you want the optional runner to offer tools, write a `tools.json` file in your member folder yourself. No tool ever creates it for you. The simplest form names the tools you want:

    {"enabled": ["sourcepoll", "files", "web", "notes"]}

You can also list exact tool definitions, as a list or inside `"tools"`:

    {"tools": [{"type": "function", "function": {"name": "notes_list", "description": "List your own notes.", "parameters": {"type": "object", "properties": {}, "required": []}}}]}

In that form, a tool is turned on when one of its definitions is listed, recognized by its name starting with `sourcepoll_`, `files_`, `web_`, or `notes_`.

## The optional runner

`hush_with_tools.py` is a small, separate runner for wearers who want the model to use tools. It reads the exact same member folder as `hush_harness.py`: `identity.txt`, the optional read-only `memory.txt`, `config.json`, `key.txt`, `tools.json`, and `hush_log.jsonl`. `hush_harness.py` itself stays unchanged.

    python3 hush_with_tools.py my_hush

- With no `tools.json`, or an empty one, it sends no tools and works like `hush_harness.py`.
- With `tools.json`, it imports only the tools you named there and offers only those to the model.
- When the model asks for a tool, the runner uses it only if you turned it on, and sends the result back to the model.
- Each turn uses at most 5 tool steps, so a turn cannot loop forever.
- Every tool call and every tool result is written openly to `hush_log.jsonl`, along with each turn.
- Type `rest` and press Enter to end. It prints "Closing lattice." and stops.

## If something goes wrong

If a command cannot do what you asked, such as a missing file, a path outside your folder, or a web address that is not http or https, you will see a short, calm note that explains it, and the details are written to that tool's log.

## Later

- **Voice and eyes (later):** optional audio and screen tools for wearers who want them.

## Core harness

If you are looking for the tool-free relay itself, start at [Hush_Harness](https://github.com/samuelsalmon3/Hush_Harness).
