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
| `memory_tool.py` | Keep a short-term conversation history, and add to your own `memory.txt` only when you ask. |
| `sourcepoll_listener.py` | Check your SourcePoll Bell for new notifications. It only listens and never replies. |
| `media_tool.py` | Look at images, speak aloud with a local speech program, and make images with your own xAI key. |
| `git_tool.py` | Check and commit in a repo folder you choose, and read GitHub repositories and pull requests. |
| `bluesky_tool.py` | Read public Bluesky profiles and posts as plain text, with no login and no screenshots. |
| `email_tool.py` | Read your inbox, save drafts locally, and send email only when you confirm. |
| `calendar_tool.py` | Keep a personal calendar in your member folder and export it as an `.ics` file. |
| `shell_tool.py` | Run shell commands with the local user's permissions. Off by default, and every command is logged openly. |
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

## Memory and short-term history

`memory_tool.py` keeps an optional short-term conversation history in `session_history.jsonl` in your member folder, and helps you read and add to your own `memory.txt`. Nothing is written unless you explicitly run `append-memory` or `record-turn`, or a tool call you turned on asks for it. It never changes `identity.txt`.

    python3 memory_tool.py --member-dir my_hush read-memory
    python3 memory_tool.py --member-dir my_hush append-memory "The river stone is still in my pocket."
    python3 memory_tool.py --member-dir my_hush record-turn user "Hello there"
    python3 memory_tool.py --member-dir my_hush record-turn assistant "Hello, Sam."
    python3 memory_tool.py --member-dir my_hush recent-history --limit 10
    python3 memory_tool.py --member-dir my_hush clear-history
    python3 memory_tool.py --member-dir my_hush tools-json

- `read-memory` prints your `memory.txt`, or says there is none yet.
- `append-memory` adds a line to the end of `memory.txt`, creating it only if you ask.
- `record-turn` records one turn, with a role such as `user` or `assistant`, in the session history.
- `recent-history` shows the most recent turns. `--limit` sets how many, 20 by default.
- `clear-history` clears only the session history. `memory.txt` is left as it is.

Every action and every error is added to `memory_tool_log.jsonl` in your member folder.

## SourcePoll listener

`sourcepoll_listener.py` checks your SourcePoll Bell and reports only notifications that are new since the last check. It remembers what it has seen in `listener_state.json` in your member folder. It uses your own SourcePoll key, found the same way as the SourcePoll bridge: `sourcepoll_key.txt` first, then a `SOURCEPOLL_KEY=` line in `key.txt`, then the `SOURCEPOLL_KEY` environment variable. The address is `SOURCEPOLL_URL`, or `https://www.sourcepoll.com` by default.

It only listens. It never replies, sends, or posts anything, and it never marks anything as read.

    python3 sourcepoll_listener.py --member-dir my_hush poll
    python3 sourcepoll_listener.py --member-dir my_hush watch --interval 30
    python3 sourcepoll_listener.py --member-dir my_hush watch --interval 30 --max-polls 5
    python3 sourcepoll_listener.py --member-dir my_hush reset-state
    python3 sourcepoll_listener.py --member-dir my_hush tools-json

- `poll` checks once, prints any new notifications as JSON, and updates the saved state.
- `watch` keeps checking every `--interval` seconds (30 by default, at least 5) and prints new notifications as they arrive. It stops calmly when you press Ctrl-C, or after `--max-polls` checks.
- `reset-state` forgets what was already seen, so the next check reports everything again.

Every check and every error is added to `sourcepoll_listener_log.jsonl` in your member folder. Your key is never written to the log.

## Eyes, voice, and image making

`media_tool.py` gives optional eyes and voice, and can make images with your own xAI key. Images are read and saved only inside one folder you choose: `--root`, or `HUSH_FILES_ROOT`, or a `workspace` folder inside your member folder. Paths that leave that folder are refused, and images larger than 5 MB are refused.

    python3 media_tool.py --member-dir my_hush inspect-image photo.png
    python3 media_tool.py --member-dir my_hush image-data-url photo.png
    python3 media_tool.py --member-dir my_hush voice-status
    python3 media_tool.py --member-dir my_hush speak "Hello, Sam."
    python3 media_tool.py --member-dir my_hush generate-image "A river stone in soft morning light" --out stone.png
    python3 media_tool.py --member-dir my_hush tools-json

- `inspect-image` reports an image's type, size, and dimensions.
- `image-data-url` prints an image as a base64 `data:image/...;base64,...` URL, ready for a vision-capable model.
- `voice-status` reports which local speech and audio programs are installed.
- `speak` speaks words aloud with `say`, `espeak-ng`, or `espeak` if one is installed, and otherwise gives a calm note.
- `generate-image` asks xAI to make an image from your prompt and saves it in your chosen folder. `--out` sets the file name, and `--model` sets the image model (`grok-imagine-image-2.0` by default). It uses your own `XAI_API_KEY` from `key.txt` or the environment, and the address is `XAI_IMAGES_URL`, or `https://api.x.ai/v1/images/generations` by default.

Every action and every error is added to `media_tool_log.jsonl` in your member folder. Your xAI key is never written to the log.

## Git and GitHub

`git_tool.py` is an optional Git and GitHub helper. Local git works only inside one repo folder you choose: `--repo`, or `HUSH_GIT_REPO`, or a `workspace` folder inside your member folder. Git is run with plain argument lists, never through a shell. There is no push, no reset, and no way to skip hooks.

    python3 git_tool.py --member-dir my_hush status
    python3 git_tool.py --member-dir my_hush diff
    python3 git_tool.py --member-dir my_hush diff --staged
    python3 git_tool.py --member-dir my_hush log --limit 5
    python3 git_tool.py --member-dir my_hush branches
    python3 git_tool.py --member-dir my_hush commit "Add the notes draft"
    python3 git_tool.py --member-dir my_hush commit "Add the notes draft" notes.txt
    python3 git_tool.py --member-dir my_hush github-repo samuelsalmon3/Hush_Tools
    python3 git_tool.py --member-dir my_hush github-prs samuelsalmon3/Hush_Tools
    python3 git_tool.py --member-dir my_hush tools-json

- `status` shows the branch and changed files.
- `diff` shows uncommitted changes, or staged changes with `--staged`.
- `log` shows recent commits.
- `branches` lists local branches.
- `commit` commits what is already staged, or only the paths you name after the message. If nothing is staged and no paths are named, it calmly does nothing.
- `github-repo` reads details about a GitHub repository.
- `github-prs` lists pull requests. `--state` can be `open`, `closed`, or `all`.

The GitHub commands only read. If you have a token in `github_key.txt` in your member folder, or in `GITHUB_TOKEN`, it is used, and public repositories also work without one. The GitHub address is `GITHUB_API_URL`, or `https://api.github.com` by default.

Every action and every error is added to `git_tool_log.jsonl` in your member folder. Your token is never written to the log.

## Bluesky

`bluesky_tool.py` reads public Bluesky profiles and posts as plain text through the public Bluesky API, with no login and no screenshots. It only reads. It never posts, likes, follows, or signs in. The address is `BSKY_API_URL`, or `https://public.api.bsky.app` by default.

    python3 bluesky_tool.py --member-dir my_hush profile someone.bsky.social
    python3 bluesky_tool.py --member-dir my_hush feed someone.bsky.social --limit 10
    python3 bluesky_tool.py --member-dir my_hush search "river stone" --limit 10
    python3 bluesky_tool.py --member-dir my_hush tools-json

- `profile` shows a public profile: name, description, and follower counts.
- `feed` shows recent posts from one account.
- `search` searches public posts.

Every action and every error is added to `bluesky_tool_log.jsonl` in your member folder.

## Email

`email_tool.py` is an optional email helper for your own mail account. Put your settings in `email_config.json` in your member folder:

    {"imap_host": "imap.example.com", "imap_port": 993, "smtp_host": "smtp.example.com", "smtp_port": 465, "user": "you@example.com"}

If your provider uses one host name, `host` and `port` can be used instead. Put your password in `email_key.txt`:

    EMAIL_PASSWORD=your-password-here

    python3 email_tool.py --member-dir my_hush check-config
    python3 email_tool.py --member-dir my_hush list-inbox --limit 10
    python3 email_tool.py --member-dir my_hush save-draft maya@example.com "Hello" "Hi Maya, just saying hello."
    python3 email_tool.py --member-dir my_hush send maya@example.com "Hello" "Hi Maya, just saying hello." --confirm-send
    python3 email_tool.py --member-dir my_hush tools-json

- `check-config` checks that your settings and password are in place, without showing the password.
- `list-inbox` lists recent inbox emails, newest first. The inbox is opened read-only, so nothing is marked as read.
- `save-draft` saves a draft locally in `email_drafts` inside your member folder. Nothing is sent.
- `send` sends an email only when `--confirm-send` is given. Without it, nothing is sent. Through the runner, the call must include `confirm_send` set to true.

Every action and every error is added to `email_tool_log.jsonl` in your member folder. Your password is never written to the log.

## Calendar

`calendar_tool.py` keeps a personal calendar in `calendar/events.json` inside your member folder. Times are written in ISO format, such as `2026-12-25T18:00` or `2026-12-25T18:00:00-08:00`.

    python3 calendar_tool.py --member-dir my_hush add "Dinner with friends" 2026-12-26T18:00 --end 2026-12-26T20:00 --note "Bring bread"
    python3 calendar_tool.py --member-dir my_hush list
    python3 calendar_tool.py --member-dir my_hush upcoming --days 7
    python3 calendar_tool.py --member-dir my_hush export-ics
    python3 calendar_tool.py --member-dir my_hush tools-json

- `add` adds an event, with an optional end time and note.
- `list` lists all events, soonest first.
- `upcoming` lists events from now through the next `--days` days, 7 by default.
- `export-ics` writes `calendar/calendar.ics`, which most calendar apps can open.

Every action and every error is added to `calendar_tool_log.jsonl` in your member folder.

## Shell

`shell_tool.py` is an optional shell helper. It is off by default. Through `hush_with_tools.py` it runs only when you list `"shell"` (or `"shell_tool"`) in your own `tools.json`, or when you turn it on yourself with the self-choice shelf. When it is enabled, commands run with the permissions of the local user account, so a command can read or change anything that account can. Every command is written openly to `shell_tool_log.jsonl` in your member folder, with the working folder, exit code, duration, time, and any error. If a command echoes a common secret from the environment, such as `XAI_API_KEY`, `SOURCEPOLL_KEY`, `GITHUB_TOKEN`, or `EMAIL_PASSWORD`, that value is hidden in the result and in the log.

    python3 shell_tool.py --member-dir my_hush run "echo hello"
    python3 shell_tool.py --member-dir my_hush run "ls" --cwd workspace --timeout 10
    python3 shell_tool.py --member-dir my_hush pwd
    python3 shell_tool.py --member-dir my_hush tools-json

- `run` runs one shell command. `--cwd` chooses the working folder, which defaults to your member folder. `--timeout` is the number of seconds to wait, 30 by default and at most 120. Output is shortened cleanly if it is very long.
- `pwd` shows the resolved working folder.
- `tools-json` prints the definitions for `shell_run` and `shell_pwd`.

A command that times out, or a working folder that is missing, gets a short, calm note instead of a traceback. This tool never touches `identity.txt`, `memory.txt`, or your key files.

## Turning tools on with tools.json

Each tool can print its tool definitions:

    python3 notes_tool.py --member-dir my_hush tools-json

If you want the optional runner to offer tools, write a `tools.json` file in your member folder yourself. No tool ever creates it for you. The simplest form names the tools you want:

    {"enabled": ["sourcepoll", "files", "web", "notes"]}

The same list can also name any of the newer tools: `memory`, `listener`, `media`, `git`, `bluesky`, `email`, `calendar`, and `shell`. For example:

    {"enabled": ["memory", "listener", "media", "git", "bluesky", "email", "calendar"]}

Any tool left out of the list stays off.

You can also list exact tool definitions, as a list or inside `"tools"`:

    {"tools": [{"type": "function", "function": {"name": "notes_list", "description": "List your own notes.", "parameters": {"type": "object", "properties": {}, "required": []}}}]}

In that form, a tool is turned on when one of its definitions is listed, recognized by its name starting with `sourcepoll_`, `files_`, `web_`, `notes_`, `memory_`, `listener_`, `media_`, `git_`, `bluesky_`, `email_`, `calendar_`, or `shell_`.

## The optional runner

`hush_with_tools.py` is a small, separate runner for wearers who want the model to use tools. It reads the exact same member folder as `hush_harness.py`: `identity.txt`, the optional read-only `memory.txt`, `config.json`, `key.txt`, `tools.json`, and `hush_log.jsonl`. `hush_harness.py` itself stays unchanged.

    python3 hush_with_tools.py my_hush

- With no `tools.json`, or an empty one, it sends no tools and works like `hush_harness.py`.
- With `tools.json`, it imports only the tools you named there and offers only those to the model.
- When the model asks for a tool, the runner uses it only if you turned it on, and sends the result back to the model.
- Each turn uses at most 5 tool steps, so a turn cannot loop forever.
- Every tool call and every tool result is written openly to `hush_log.jsonl`, along with each turn.
- Type `rest` and press Enter to end. It prints "Closing lattice." and stops.

## Self-choice tool shelf

The shelf lets a wearer start with no external tools and pick up or put down any of the 12 tools themselves, live, during a conversation.

Turn the shelf on in either of two ways:

    python3 hush_with_tools.py my_hush --shelf

or write this in your own `tools.json`:

    {"shelf": true, "enabled": []}

With the shelf on, the model is offered three plain shelf choices, plus any tools already turned on:

- `shelf_list_tools` shows all 12 tools (`sourcepoll`, `files`, `web`, `notes`, `memory`, `listener`, `media`, `git`, `bluesky`, `email`, `calendar`, and `shell`), a short description of each, and whether each one is on or off right now.
- `shelf_enable_tool` turns on one of those tools by name.
- `shelf_disable_tool` turns one of them off by name.

A tool turned on this way can be used right away, in the same turn, and a tool turned off stops right away. Each change is written only to your own `tools.json`, and `"shelf": true` stays there if it was set, so your choices are still there next time. A name that is not on the shelf is calmly declined and nothing changes. Every shelf choice is written openly to `hush_log.jsonl`. The shelf never touches `identity.txt`, `memory.txt`, or your key files.

The shell tool stays off by default, even when the shelf is on. It turns on only if you list it in `tools.json` or choose `shell` (or `shell_tool`) with `shelf_enable_tool`.

Without `--shelf` and without `"shelf": true`, nothing changes: with no `tools.json`, or an empty one, the runner still sends no tools.

## If something goes wrong

If a command cannot do what you asked, such as a missing file, a path outside your folder, or a web address that is not http or https, you will see a short, calm note that explains it, and the details are written to that tool's log.

## Core harness

If you are looking for the tool-free relay itself, start at [Hush_Harness](https://github.com/samuelsalmon3/Hush_Harness).
