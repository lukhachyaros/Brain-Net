# Project Brain Index
*Generated: 2026-12-09T09:18:31.992118+00:00*

## Description
Persistent graph memory for AI coding agents. Stop re-reading entire repositories every session.

## Brain Health
Active: 22 | Stale: 0 | Open Bugs: 1 | Open Tasks: 0 | Decisions: 9

## Main Modules
- **(root)/** (5 files)
- **project-brain/** (4 files)
- **.github/** (1 files)
- **tests/** (1 files)

## Central Nodes
- `file:project-brain/scripts/brain.py` (file, 13 links): Brain-Net v2.0.1 stdlib-only core engine with lean .cache.json, query-driven BM25, wake/context/batch/resolve, lint --fi
- `file:project-brain/SKILL.md` (file, 9 links): Slim runtime skill definition documenting v2.0 wake, query, context, batch, resolve, lint --fix, digest, and serve workf
- `file:project-brain/assets/agent-block.md` (file, 6 links): Compact 597-char managed instruction block directing agents to use wake, query/context, batch, and lint --fix + digest.
- `decision:20261209091822-brainnet-v201-performance-and` (decision, 6 links): Implemented lean metadata cache with O(1) appends, query-driven BM25 with exact-ID fast path and strict token budgets, n
- `file:README.md` (file, 4 links): Repository documentation covering Brain-Net v2.0 Quick Start, CLI reference, 10 language parsers, hybrid BM25 retrieval,
- `file:tests/test_brain.py` (file, 3 links): Development unittest suite with 126 tests (76 baseline + 50 v2.0/v2.0.1 tests) covering locking, lean cache, parsers, BM
- `file:project-brain/assets/viewer.html` (file, 3 links): Self-contained HTML5 Canvas graph viewer v2.0 with paginated /api/graph loading, ISO ?since= polling, XSS-safe DOM liste
- `decision:20261121071955-slim-runtime-skill-package` (decision, 2 links): Consumer installations copy only SKILL.md, brain.py, agent-block.md, and viewer.html. Package README, documentation imag
- `decision:20261121071439-oneshot-persistent-project-setup` (decision, 2 links): The init command performs instruction injection, scan, and digest automatically; injected instructions persist activatio
- `decision:20261120112603-use-jsonl-appendonly-format` (decision, 2 links): JSONL chosen for git-friendly diffs, atomic appends, and simple conflict resolution via last-write-wins.

## Recent Decisions
- **Brain-Net v2.0.1 Performance and Retrieval Overhaul** (`decision:20261209091822-brainnet-v201-performance-and`): Implemented lean metadata cache with O(1) appends, query-driven BM25 with exact-ID fast path and strict token budgets, non-code orphan exemption with capped lint, wake/context/batch/resolve CLI, and paginated XSS-safe viewer.
- **Slim runtime skill package** (`decision:20261121071955-slim-runtime-skill-package`): Consumer installations copy only SKILL.md, brain.py, agent-block.md, and viewer.html. Package README, documentation images, and test suite stay outside the runtime skill folder.
- **One-shot persistent project setup** (`decision:20261121071439-oneshot-persistent-project-setup`): The init command performs instruction injection, scan, and digest automatically; injected instructions persist activation across later sessions and --skip-bootstrap provides an escape hatch.
- **Adaptive budgeted graph retrieval** (`decision:20261121070811-adaptive-budgeted-graph-retrieval`): Use adaptive graph depth and a token budget for query retrieval; superseded nodes are excluded and superseding decisions mark old records inactive.
- **Rewrite README installation guidance** (`decision:20261121013819-rewrite-readme-installation-guidance`): Split skill installation from project initialization, add prerequisites, copy layout, Windows commands, verification, and clear agent locations.

## Stale Files (Need Re-reading)
- None. All indexed files are fresh.

## Nodes Needing Summary
- None. All nodes are summarized.

## Open Tasks
- None.

## Open Bugs
- [!] **Windows TemporaryDirectory cleanup** (`bug:20261120112604-windows-temporarydirectory-cleanup`): On Windows, TemporaryDirectory sometimes fails to clean up due to file locks. Tests leave temp dirs behind.
