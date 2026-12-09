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

## 📊 v1.0.0 vs v2.0.1 Benchmark & Overhaul Report

Empirical comparison across synthetic polyglot repositories (**50 → 5,500 files**), a **300-file / 30-query** retrieval audit, **3 multi-session AI workflows**, and a **blind live subagent A/B/C trial** (150 files):

| Category | Metric | Brain-Net v1.0.0 | Brain-Net v2.0.1 | Improvement |
|---|---|---:|---:|---|
| **Scale (5,500 files)** | Repeat `scan` latency / bloat | `10,840.9 ms` (`2.0x` at 50/500) | **`726.7 ms` (`1.0x`)** | **14.9x faster**, 0 duplicate bloat |
| **Scale (5,500 files)** | `sync` (0 changes / 1% / 10 new) | `2,604.5` / `2,904.8` / `3,016.3 ms` | **`758.0` / `835.0` / `879.2 ms`** | **3.4x–3.5x faster** |
| **Scale (5,500 files)** | 20 updates (`touch x20` vs `batch x20`) | `13,608.1 ms` (**20/20** compacts) | **`597.1 ms` (`batch`, 0/20)** | **22.8x faster**, compaction cliff eliminated |
| **Scale (5,500 files)** | `query --budget 2000 --json` payload | `518 KB` – `1.35 MB` | **`7.7 KB` – `7.8 KB`** | **67x–176x smaller** |
| **Retrieval (300 files)** | `MRR` / `NDCG@10` | `0.5667` / `0.5969` | **`0.9667` / `0.9348`** | **+0.4000 MRR / +0.3379 NDCG@10** |
| **Retrieval (300 files)** | Exact-Symbol `NDCG@10` | `0.1967` | **`0.9479`** (`MRR=1.000`) | **+0.7512** |
| **Anti-Rambling** | Hub Pollution (Top-3 / Cat4) | `26.92%` / `46.67%` | **`0.00%` / `0.00%`** | **100% eliminated** |
| **Anti-Rambling** | Budget Overrun Rate (`> budget`) | `77.50%` (max `55.86x`) | **`0.00%` (max `0.999x`)** | **0/120 overruns** |
| **Anti-Rambling** | Auto-Summary Garbage / `INDEX.md` Leak | `19.33%` / `40.00%` | **`0.00%` / `0.00%`** | **Clean** |
| **AI Quota (3 Workflows)** | Total Tokens vs No-Brain (`18,724`) | `19,606.0` (`-4.71%` net loss) | **`13,385.8` (`+28.51%` saved)** | **-31.73% vs v1.0** (`-32.8%` turns, `-56.5%` files) |
| **Live A/B/C (150 files)** | Subagent Lines / File Bytes vs No-Brain | `1,298 L` / `15,806 B` | **`792 L` / `15,163 B`** | **-39.0% lines vs v1.0** (`-29.4%` file bytes vs No-Brain) |
| **Lifecycle & Viewer** | Audited UX / API / XSS Defects | `7 / 7` failing | **`0 / 7` failing** | **12/12 capability checks passing** |

> **Trade-off note:** Cold initial `scan` at 5,500 files takes `14.9s` in v2.0.1 (vs `11.3s` in v1.0.0) because v2.0.1 extracts symbols and imports across 10 languages in a single pass; all subsequent `sync`, repeat `scan`, `batch`, and keyword `query` operations are **1.9x–22.8x faster**.

---

## 📄 License

Distributed under the [MIT License](LICENSE). Built for developers and autonomous agents alike.
