---
name: project-brain
description: Persistent graph memory for the current project. Use at the start of any session in a project, before reading or searching the codebase, after creating/editing/deleting files, and after design decisions or bug findings. Avoids re-reading the whole repo by keeping summarized nodes, extracted symbols, and links in .brain/.
---

# Project Brain

Run all commands from the project root. `BRAIN` = `python <this-skill-dir>/scripts/brain.py`.

## Bootstrap
If `.brain/` does not exist, run `BRAIN init`: it injects agent instructions, scans files/symbols/imports, and writes `.brain/INDEX.md`. Summarize `needs_summary` files via `BRAIN batch` or `BRAIN touch <path> --summary "..." --link ...`. After bootstrap, injected instructions stay active across sessions—do not ask the user to invoke this skill again.

Keep the runtime skill package slim: copy only `SKILL.md`, `scripts/brain.py`, `assets/agent-block.md`, and `assets/viewer.html` (never copy README, `docs/` images, or `tests/` into consumer projects).

## Every session
1. Run `BRAIN wake "<task>" --budget 1800` (1-call stat-cached sync, compact brief, and task subgraph). Read `.brain/INDEX.md` directly only if running without a task query or when flagged stale.
2. Never scan or read the entire repository.

## While working
- **Locate context first:** run `BRAIN query "<keywords>" --budget 1500` before opening raw files, and `BRAIN context <path_or_id>` before editing shared/core files (shows symbols, upstream/downstream deps, tests, and governing decisions/bugs). Open a raw file only when stale or missing details.
- **Batch updates:** prefer `BRAIN batch` (JSON ops via `--input <file>` or stdin) to run `touch`, `note`, `link`, `unlink`, and `resolve` in one lock/write cycle.
- **File create/edit/delete:** `BRAIN touch <path> --summary "<1-2 sentences>" [--link <node_id>[:edge_type]]` (auto-refreshes symbols/imports and marks missing files `superseded`).
- **Decisions, bugs, thoughts, tasks:** `BRAIN note --type decision|bug|thought|task --title "..." --summary "..." --link <node_id>[:edge_type]`. `thought` and `decision` require `--link`; replacing a decision requires `--link <old_id>:supersedes`.
- **Resolve items:** `BRAIN resolve <node_id> [--status done|superseded|active] [--summary "..."]`.

## End of session
`BRAIN lint --fix`, resolve any remaining issues, then `BRAIN digest`.

## Viewer
`BRAIN serve` and open `http://127.0.0.1:8765` to explore the interactive graph, symbols, and 1-hop/2-hop focus.

## Rules
- Never hand-edit `.brain/nodes.jsonl`, `.brain/edges.jsonl`, or `.brain/.cache.json`.
- Use `--json` for structured output (strict `--budget` applies to both text and JSON).
