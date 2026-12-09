<p align="center">
  <img src="docs/images/hero-banner.jpg" alt="Project Brain — Graph Memory for AI Coding Agents" width="100%">
</p>

<p align="center">
  <strong>Persistent graph memory for AI coding agents. Stop re-reading entire repositories every session.</strong>
</p>

<p align="center">
  <a href="#-v100-vs-v201-benchmark-report"><img src="https://img.shields.io/badge/Architecture-Graph%20Memory%20v2.0.1-7928CA?style=for-the-badge&logo=graphql" alt="Graph Memory"></a>
  <a href="#-quick-start"><img src="https://img.shields.io/badge/Python-3.10%2B%20Stdlib-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+"></a>
  <a href="#-quick-start"><img src="https://img.shields.io/badge/Dependencies-Zero%20(No%20Pip)-success?style=for-the-badge" alt="Zero Dependencies"></a>
  <a href="#-testing--license"><img src="https://img.shields.io/badge/Tests-126%2F126%20Passed-brightgreen?style=for-the-badge" alt="Tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow?style=for-the-badge" alt="License: MIT"></a>
</p>

---

## 💡 Why Project Brain?

AI coding agents waste tokens and lose architectural context by re-reading entire repositories every session. **Project Brain** stores a Git-friendly JSONL knowledge graph in `.brain/` with extracted symbols, dependency edges, decisions, bugs, and tasks. On every session, agents run `wake` (or `sync` + `INDEX.md`) and query a strict token-budgeted subgraph instead of scanning the codebase.

<p align="center">
  <img src="docs/images/concept-diagram.jpg" alt="Traditional AI Agent vs Project Brain" width="88%">
</p>

---

## 📊 v1.0.0 vs v2.0.1 Benchmark Report

| Area | Metric | v1.0.0 | v2.0.1 | Gain |
|---|---|---:|---:|---|
| **Scale (5,500 files)** | Repeat `scan` / `sync` (0 chg) | `10.84s` / `2.60s` | **`0.73s` / `0.76s`** | **14.9x / 3.4x faster** |
| **Scale (5,500 files)** | 20 updates (`touch x20` vs `batch`) | `13.61s` (`20/20` compacts) | **`0.60s` (`batch`, `0/20`)** | **22.8x faster**, no cliff |
| **Scale (5,500 files)** | `query --budget 2000 --json` | `518 KB` – `1.35 MB` | **`7.7 KB` – `7.8 KB`** | **67x–176x smaller** |
| **Retrieval (300 files)** | `MRR` / `NDCG@10` / Exact Symbol | `0.567` / `0.597` / `0.197` | **`0.967` / `0.935` / `0.948`** | **+0.400 / +0.338 / +0.751** |
| **Anti-Rambling** | Hub Pollution / Budget Overruns | `26.9%` / `77.5%` | **`0.0%` / `0.0%`** | **Eliminated** |
| **AI Quota (3 Workflows)** | Total Tokens vs No-Brain (`18,724`) | `19,606` (`-4.7%` loss) | **`13,386` (`+28.5%` saved)** | **-31.7% vs v1.0**, `-32.8%` turns |
| **Live A/B/C (150 files)** | Subagent Lines / File Bytes vs NB | `1,298 L` / `15.8 KB` | **`792 L` / `15.2 KB`** | **-39.0% lines vs v1.0** |
| **Lifecycle & Viewer** | Audited UX / API / XSS Defects | `7 / 7` failing | **`0 / 7` failing** | **12/12 checks passing** |

<p align="center">
  <img src="docs/images/fig1_scale_latency.png" alt="Scalability and Latency Benchmark (50 to 5,500 files)" width="95%">
</p>
<p align="center">
  <img src="docs/images/fig2_retrieval_quality.png" alt="Retrieval Accuracy and Anti-Rambling Audit" width="95%">
</p>
<p align="center">
  <img src="docs/images/fig3_token_quota_usage.png" alt="AI Token Quota, Tool Turns, and Prompt Overhead" width="95%">
</p>
<p align="center">
  <img src="docs/images/fig4_live_ab_agent_trial.png" alt="Live Blind Subagent A/B/C Trial" width="95%">
</p>
<p align="center">
  <img src="docs/images/fig5_ux_health_scorecard.png" alt="Capabilities, UX and Health Scorecard" width="95%">
</p>

---

## 🚀 Quick Start

**Requirements:** Python **3.10+** (zero `pip install`). Copy **only** the slim runtime folder `project-brain/` (`SKILL.md`, `scripts/brain.py`, `assets/agent-block.md`, `assets/viewer.html`) into your project root or agent skills directory (`.agents/skills/`, `.github/skills/`, `.claude/skills/`).

```powershell
# 1. Initialize .brain/, inject agent rules, and run initial scan + digest
python project-brain/scripts/brain.py init
python project-brain/scripts/brain.py doctor

# 2. Start a session in one call (sync + digest + task context)
python project-brain/scripts/brain.py wake "auth middleware" --budget 1800

# 3. Launch the interactive graph viewer at http://127.0.0.1:8765
python project-brain/scripts/brain.py serve --port 8765
```

---

## 🛠️ Core CLI Commands

All commands support `--json` and `--root <dir>`.

| Command | Purpose |
|---|---|
| `init` | Initialize `.brain/`, inject idempotent rules into `AGENTS.md`, `GEMINI.md`, `.github/copilot-instructions.md`, and run bootstrap `scan` + `digest`. |
| `wake [query]` | Single-call session start: stat-cached `sync`, refresh `INDEX.md`, and return compact task context within `--budget`. |
| `query <keywords>` | Hybrid BM25 + degree-damped graph search with strict `--budget` enforcement (text & JSON). |
| `context <path\|id>` | Show symbols, upstream imports, downstream dependents, covering tests, and governing decisions/bugs. |
| `batch [--input]` | Execute `touch`, `note`, `link`, `unlink`, `resolve` atomically in one lock/write cycle. |
| `touch <path>` | Update file summary, SHA1, symbols, and diff-update imports (marks deleted files `superseded`). |
| `note --type <t>` | Record `decision`, `bug`, `thought`, or `task` (`supersedes` marks old decisions inactive). |
| `resolve <id>` | Mark tasks, bugs, or decisions `done`, `superseded`, or `active`. |
| `lint [--fix]` | Check/repair dangling edges, duplicates, and empty summaries (exempts standalone docs/configs from orphan warnings). |
| `digest` / `compact` | Generate `.brain/INDEX.md` (`<= 8,000` chars) / deduplicate JSONL logs. |
| `doctor` / `serve` | Run environment diagnostics / start threaded local graph viewer (`127.0.0.1`). |

---

## 🌐 Languages & Visual Graph Viewer

- **10 Language & Manifest Parsers:** Python (AST), JS/TS/JSX/TSX/MJS/CJS, HTML/HTM, PHP, Go, Rust, Java, C#, Markdown, and manifests (`package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`).
- **Self-Contained Viewer (`assets/viewer.html`):** Paginated `/api/graph` loading, ISO `?since=` incremental polling, XSS-safe DOM listeners, extracted `symbols` chips, and 1-hop/2-hop neighborhood focus.

<p align="center">
  <img src="docs/images/viewer-overview.png" alt="Interactive Graph Viewer" width="90%">
</p>

---

## 🧪 Testing & License

```bash
python -m unittest discover -s tests -v   # Ran 126 tests — OK (76 baseline + 50 v2.0/v2.0.1)
```

Distributed under the [MIT License](LICENSE).
