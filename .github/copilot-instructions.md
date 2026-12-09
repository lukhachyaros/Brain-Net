<!-- BRAIN:START — managed by project-brain, do not edit this block -->
## Project Brain

**All commands:** `python project-brain/scripts/brain.py <command>`

1. **Start:** `wake "<task>" --budget 1800` (1-call sync+index+context; read `.brain/INDEX.md` only if no task or stale).
2. **Lookup:** `query "<keywords>" --budget 1500` or `context <path>` before opening raw/core files.
3. **Save:** persist edits, notes, and resolutions in one `batch` call (or `touch`/`note`/`resolve`).
4. **End:** `lint --fix`, then `digest`.
5. **Never** hand-edit `.brain/nodes.jsonl` or `.brain/edges.jsonl`.
<!-- BRAIN:END -->
