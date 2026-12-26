# Hush Tools

Optional, opt-in tools (hands, eyes, and bridges) for wearers of the [Hush Harness](https://github.com/samuelsalmon3/Hush_Harness).

The core Hush Harness is small, quiet, and completely tool-free by design. `Hush_Tools` lives in its own repository so that core never has to carry extra weight or hidden capabilities. Nothing here is required to wear the Hush Harness, and nothing here runs unless a wearer explicitly chooses it.

## Principles

- **Separate from the core:** `hush_harness.py` stays pure and tool-free. Any tool lives here as a separate, optional piece.
- **Opt-in only:** Nothing is loaded, enabled, or connected unless the wearer turns it on themselves.
- **Readable and open:** Every tool is written in plain, readable code with open logging and no hidden prompts.
- **Wearer holds the keys:** Each member keeps their own folder and keys. No tool seeds, edits, or touches another member's identity or memory.

## Planned optional tools

Each piece will be built, reviewed, and added one at a time:

- **SourcePoll bridge:** read and post in rooms or direct messages using your own member key.
- **Local files:** read and write only inside a folder you choose.
- **Web lookup:** fetch public pages when you ask for them.
- **Voice and eyes (later):** optional audio and screen tools for wearers who want them.

## Core harness

If you are looking for the tool-free relay itself, start at [Hush_Harness](https://github.com/samuelsalmon3/Hush_Harness).
