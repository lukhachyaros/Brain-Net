<p align="center">
  <img src="docs/images/hero-banner.jpg" alt="Project Brain — Graph Memory for AI Coding Agents" width="100%">
</p>

<p align="center">
  <strong>Persistent graph memory for AI coding agents. Stop re-reading entire repositories every session.</strong>
</p>

<p align="center">
  <a href="#why-project-brain"><img src="https://img.shields.io/badge/Architecture-Graph%20Memory-7928CA?style=for-the-badge&logo=graphql" alt="Graph Memory"></a>
  <a href="#requirements"><img src="https://img.shields.io/badge/Python-3.10%2B%20Stdlib-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+"></a>
  <a href="#dependencies"><img src="https://img.shields.io/badge/Dependencies-Zero%20(No%20Pip)-success?style=for-the-badge" alt="Zero Dependencies"></a>
  <a href="#tests"><img src="https://img.shields.io/badge/Tests-126%2F126%20Passed-brightgreen?style=for-the-badge" alt="Tests"></a>
  <a href="#platforms"><img src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-blue?style=for-the-badge" alt="Cross-Platform"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow?style=for-the-badge" alt="License: MIT"></a>
</p>

---

## 💡 Why Project Brain?

Every time an AI coding agent (Antigravity, Codex, Copilot, Claude Code) opens a project or starts a new session, it faces the same bottleneck: **re-reading files repeatedly**, blowing through context limits, and burning through API tokens without remembering architectural decisions made minutes or days ago.

<p align="center">
  <img src="docs/images/concept-diagram.jpg" alt="Problem vs Solution: Traditional AI Agent vs Project Brain" width="90%">
</p>

**Project Brain** equips your project with an append-only, Git-friendly knowledge graph stored directly in `.brain/`. In **v2.0**, the engine pairs symbol extraction and stat-cached sync with hybrid BM25 + degree-damped graph retrieval, strict token budgeting, and single-call session startup (`wake`) and batched mutations (`batch`)—eliminating repository re-scans and minimizing per-session prompt overhead.

---

## 🎨 Interactive Visual Graph Viewer

Curious about how your AI models the structure and design of your project? Run `brain serve` to explore the live interactive network in your browser.

<p align="center">
  <img src="docs/images/viewer-overview.png" alt="Force-Directed Graph Viewer Overview" width="95%">
</p>

<p align="center">
  <img src="docs/images/viewer-detail-panel.png" alt="Detail Panel with Node Inspection" width="95%">
</p>

### Viewer Highlights:
- **100% Self-Contained:** Single HTML file (`assets/viewer.html`), no CDN, no external frameworks, no npm dependencies.
- **Paginated Large-Graph Canvas:** Automatically paginates `/api/graph` (`limit=1000`) to load 100% of nodes in large repositories (`1,000+` nodes) using an $O(N)$ spatial-grid force simulation.
- **Deep Exploration:** Real-time search across IDs, titles, **extracted symbols**, summaries, and tags; **Auto** vs **Agent** summary provenance badges; symbol chips; multi-type/status filtering; timeline playback; and **1-hop / 2-hop** neighborhood focus toggling.
- **Jitter-Free Live Polling:** Incremental ISO-8601 `?since=` polling syncs new or updated nodes and edges every 1.5 seconds without resetting camera position or reheating layout on no-op ticks, with full touch tap support.
- **XSS-Hardened & Theme-Aware:** Zero inline event handlers, DOM-escaped filter selects, and adaptive dark/light themes.

---

## 🔄 Core Workflow & v2.0 Architecture

Project Brain simplifies agent operations into a compact, token-budgeted feedback loop:

<p align="center">
  <img src="docs/images/workflow-pipeline.jpg" alt="Project Brain Workflow Pipeline: Scan, Sync, Query, Digest" width="95%">
</p>

1. **`wake` (or `brief`)**: Single-call session start running stat-cached `sync`, compact digest summary, active decisions, open bugs/tasks, and optional task context inside `--budget`.
2. **`scan` & Language Parsers**: Fast `os.scandir` walk with nested `.gitignore` and noise/lockfile filtering; parses imports and top-level **symbols** across **Python, JS/TS (`.js`, `.jsx`, `.ts`, `.tsx`, `.mjs`, `.cjs`), HTML (`.html`, `.htm`), PHP, Go, Rust, Java, and C#**. Incremental scans emit only changed nodes and prune removed import edges.
3. **`sync` (Stat-Cached)**: Checks `(mtime_ns, size)` against `.brain/.cache.json` before SHA-1 hashing, resurrects recreated files, refreshes symbols/imports, and outputs **only** stale, new, or deleted paths.
4. **`query` (BM25 + Degree-Damped Graph Retrieval)**: Splits `camelCase`/`snake_case`/path tokens, filters stopwords, scores fields (`id`/`path`, `symbols`, `title`, `tags`, `summary`) with BM25, excludes superseded nodes from traversal, applies degree-damped BFS proximity boost (`1 / sqrt(degree)`), and strictly enforces `--budget` across both text and `--json`.
5. **`context` (or `impact`)**: Reverse-dependency blast-radius view surfacing summary, symbols, upstream imports, downstream dependents, covering tests, and governing decisions/bugs/tasks.
6. **`batch` & `resolve`**: Execute multiple `touch`, `note`, `link`, `unlink`, and `resolve` (`done`/`superseded`/`active`) updates atomically in one lock/write cycle.
7. **`digest` & `lint --fix`**: Builds `.brain/INDEX.md` ($\le$ 8,000 chars) prioritized by centrality, recency, active decisions (excluding superseded ones), open tasks, and open bugs; `lint --fix` compacts duplicates, prunes dangling edges, and backfills structural auto-summaries.

---

## 🚀 Quick Start

### 1. Requirements

- Python **3.10 or higher**
- Zero external dependencies (no `pip install`)
- Run commands from the target project's root directory

Verify Python:

```powershell
python --version
```

### 2. Install the Slim Runtime Skill

Copy only the runtime skill files into your repository (do not copy `README.md`, `docs/`, or `tests/` into consumer projects):

```text
my-project/
├── project-brain/
│   ├── SKILL.md
│   ├── scripts/
│   │   └── brain.py
│   └── assets/
│       ├── agent-block.md
│       └── viewer.html
└── <your project source>
```

Supported auto-discovery directories by agent:

| Agent | Skill Directory |
|---|---|
| Antigravity | `.agents/skills/project-brain/` |
| Codex | `.agents/skills/project-brain/` or `.agent/skills/project-brain/` |
| GitHub Copilot | `.github/skills/project-brain/` |
| Claude Code | `.claude/skills/project-brain/` |

> For the simplest setup, keep `project-brain/` directly at your project root. Cross-drive global installs (e.g., skill on `C:` and repository on `D:`) are also supported on Windows.

Example installation with PowerShell:

```powershell
Copy-Item -Recurse ".\project-brain" "D:\my-project\project-brain"
```

### 3. Initialize Project Brain

From the root of the repository you want to track, run:

```powershell
python project-brain/scripts/brain.py init
python project-brain/scripts/brain.py doctor
```

After initialization:

- `init` bootstraps `.brain/`, scans source files/symbols/imports, and generates `.brain/INDEX.md`.
- Compact v2.0 instructions (~150 tokens) are injected into `AGENTS.md`, `GEMINI.md`, and `.github/copilot-instructions.md` so future sessions apply automatically without re-invoking the skill.
- `.brain/*.lock` and `.brain/.cache.json` are automatically added to `.gitignore`.

On subsequent sessions, agents start with one command:

```powershell
python project-brain/scripts/brain.py wake "implement auth middleware" --budget 1800
```

### 4. Launch the Visual Graph Viewer

```powershell
python project-brain/scripts/brain.py serve --port 8765
```

Then open **http://127.0.0.1:8765** in your browser.

---

## 🧩 Supported AI Coding Agents

`project-brain` is strictly **agent-agnostic**. It requires no special APIs, interacting entirely via CLI commands, `SKILL.md`, and markdown instruction blocks.

| Agent / Environment | Location | Setup Method |
|---|---|---|
| **Antigravity** | `.agents/skills/project-brain/` | Auto-detected via `SKILL.md` |
| **Codex** | `.agent/skills/project-brain/` | Auto-configured via `AGENTS.md` |
| **VS Code Copilot** | `.github/skills/project-brain/` | Auto-configured via `.github/copilot-instructions.md` |
| **Claude Code** | `.claude/skills/project-brain/` | Auto-configured via `AGENTS.md` |
| **Cursor / Others** | Any folder in repo | Point agent to `SKILL.md` or run `init` |

---

## 🛠️ CLI Command Reference

All commands support the `--json` flag for structured agent consumption and exit code `!= 0` on error.

| Command | Description |
|---|---|
| `init` | Initialize `.brain/`, `config.json`, inject compact (~150-token) agent rules, and run bootstrap scan/digest. |
| `doctor` | Self-diagnostic check: Python version $\ge$ 3.10, permissions, stale lock detection, JSONL syntax, marker integrity. |
| `wake [query] [--budget 1800]` | Single-call session start (alias `brief`): stat-cached sync + compact brief + optional task query context. |
| `scan` | Incremental scan respecting nested `.gitignore` and noise/lockfile globs; extracts symbols and import edges across 8 languages. |
| `sync` | Stat-cached `(mtime_ns, size)` + SHA1 check; resurrects recreated files and emits **only** stale, new, or deleted paths. |
| `query <keywords>` | Hybrid BM25 + degree-damped graph search (`--depth 0`, `--budget 1500`); strict token caps for text and `--json`. |
| `context <path_or_id>` | Reverse-dependency blast radius (alias `impact`): symbols, upstream imports, downstream callers, tests, decisions/bugs. |
| `touch <path> --summary "..."` | Update summary (`--tags`, `--link`), refresh symbols/imports, or mark deleted files `superseded`. |
| `note --type <type> --title "..."` | Record a `thought`, `decision`, `task`, or `bug` (`thought`/`decision` require `--link`; supports `:supersedes`). |
| `resolve <node_id>` | Resolve an open `task`, `bug`, or `decision` (`--status done\|superseded\|active`, optional `--summary`). |
| `batch [--input <file>]` | Execute a JSON array of `touch`, `note`, `link`, `unlink`, and `resolve` actions atomically in one lock/write cycle. |
| `link <src> <dst> --type <type>` | Create a directed relation edge (`imports`, `depends_on`, `implements`, `tests`, etc.). |
| `unlink <src> <dst>` | Tombstone and remove an edge relation between two nodes. |
| `digest` | Compile `.brain/INDEX.md` within strict budget ($\le$ 8,000 chars), excluding superseded decisions and surfacing open bugs. |
| `compact` | Deduplicate append-only JSONL logs, purge deleted edge tombstones, and rewrite atomically. |
| `lint [--fix] [--verbose]` | Detect code/concept orphan nodes, dangling edges, empty summaries, uncompacted bloat; `--fix` repairs and backfills cleanly. |
| `serve [--port 8765]` | Start threaded local HTTP server bound to `127.0.0.1` serving the paginated viewer and `/api/graph`. |

---

## 🌐 Supported Language Parsers

| Language | Extensions | Extracted Relationships & Symbols |
|---|---|---|
| **Python** | `.py` | AST imports (`import`, relative `from .`), classes, functions, async functions |
| **JavaScript / TypeScript** | `.js`, `.jsx`, `.ts`, `.tsx`, `.mjs`, `.cjs` | ESM, CommonJS `require`, dynamic `import()`, re-exports, `@/` aliases, functions, classes, interfaces, types |
| **HTML** | `.html`, `.htm` | `<script src>`, `<link href>`, root-relative static resolution, section headings |
| **PHP** | `.php` | `include`, `require`, `include_once`, `require_once`, classes, functions |
| **Go** | `.go` | `import` blocks/specs mapped to local packages, structs, interfaces, functions |
| **Rust** | `.rs` | `mod` declarations & `use crate::`/`super::`, structs, enums, traits, functions |
| **Java** | `.java` | Local `import` resolution, classes, interfaces, enums, records |
| **C#** | `.cs` | `using` directives resolved to local namespaces, classes, interfaces, structs, records |
| **Markdown & Manifests** | `.md`, `package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod` | Section headings, clean project descriptions (skipping HTML/badges), package metadata |

---

## 📂 Storage & Data Architecture

All project state lives inside `.brain/` at the project root:

```text
.brain/
├── nodes.jsonl      # Append-only node records (last-write-wins)
├── edges.jsonl      # Append-only edge records
├── INDEX.md         # Generated digest read at session start (<= 8,000 chars)
├── config.json      # Ignore globs, token limits, language parser flags
├── .cache.json      # Disposable metadata & file-stat cache (gitignored)
└── *.lock           # Cross-platform atomic file locks (automatically gitignored)
```

### Key Principles:
- **Git-Friendly & Non-Cliff Compaction:** JSONL records are append-only with sorted keys; ratio-based auto-compaction avoids full rewrites when active repositories grow past 5,000 nodes.
- **Concurrency-Safe:** Cross-platform advisory locks (`msvcrt` on Windows, `fcntl` on POSIX) with 60-second stale lock recovery and lock-free-metadata read paths.
- **Zero Dependencies:** Pure Python 3.10+ standard library (`pathlib`, `ast`, `json`, `hashlib`, `http.server`, `urllib`).

---

## 🧪 Testing & Validation

The test suite in `tests/test_brain.py` executes **126 tests (76 baseline + 50 v2.0 tests)** without external test runners:

```bash
# Run using Python stdlib unittest:
python -m unittest discover -s tests -v

# Or directly:
python tests/test_brain.py

# Or with pytest:
pytest tests/test_brain.py -v
```

```text
Ran 126 tests — OK (126 passed, 0 failed, 0 skipped)
```

- ✅ **Parsers**: Python AST, JS/TS (`.js`/`.ts`/`.mjs`/`.cjs`), HTML, PHP, Go, Rust, Java, and C# import + symbol extraction.
- ✅ **Retrieval & Budgeting**: BM25 field scoring, identifier splitting, stopword filtering, degree-damped hub resistance, and strict `--budget` caps.
- ✅ **Workflow & Scale**: Stat-cached `sync`, incremental `scan`, `wake`, `context`, `batch`, `resolve`, `lint --fix`, and ratio-based compaction.
- ✅ **Concurrency & Viewer**: Atomic writes, lock contention timeouts, `/api/graph` ISO `?since=` filtering, and paginated large-graph responses.

---

## 📄 License

Distributed under the [MIT License](LICENSE). Built for developers and autonomous agents alike.
