#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
project-brain: Persistent Graph Memory for AI Coding Agents (v2.0)
==================================================================

CLI tool providing graph-structured, persistent knowledge memory stored in
`.brain/` at the project root. Keeps a summarized knowledge graph of files,
symbols, decisions, thoughts, bugs, tasks, and code dependencies so AI coding
agents stay strictly focused and within token budgets.

Hard Constraints:
- Python 3.10+ stdlib ONLY. No external pip dependencies.
- Cross-platform: Windows 11, macOS, Linux (pathlib everywhere, UTF-8 file I/O).
- Append-only JSONL format for nodes and edges (single source of truth).
- Disposable `.brain/.cache.json` acceleration index (stat, graph, BM25).
- Atomic writes via temporary files and os.replace().
- Cross-platform file locking with timeout and stale lock detection.
- All commands support the global --json flag for machine consumption.
- Exit code != 0 on error with actionable diagnostics.
"""

from __future__ import annotations

import argparse
import ast
from collections import deque
import contextlib
import dataclasses
import datetime
from datetime import timezone
import hashlib
import http.server
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import sys
import threading
import time
from typing import Any, Callable, Dict, Generator, Iterable, List, Optional, Sequence, Set, Tuple, Union
import urllib.parse

# Platform-specific file locking support
if sys.platform == "win32":
    import ctypes
    import ctypes.wintypes as wintypes
    import msvcrt
else:
    import fcntl


# ============================================================================
# CONSTANTS & CONFIGURATION DEFAULTS
# ============================================================================

VERSION = "2.0.0"
SCHEMA_VERSION = 1
DEFAULT_PORT = 8765
DEFAULT_LOCK_TIMEOUT = 10.0
DEFAULT_STALE_LOCK_AGE = 60.0
DEFAULT_MAX_TOKENS = 2000
MAX_INDEX_CHARACTERS = 8000
MAX_SUMMARY_LENGTH = 280
BINARY_CHECK_BYTES = 8192
MAX_TEXT_FILE_BYTES = 2 * 1024 * 1024  # 2 MiB guard for generated dumps/logs
COMPACT_THRESHOLD = 5000
COMPACT_BLOAT_RATIO = 1.5
COMPACT_EXCESS_LINES = 1000
MAX_SYMBOLS_PER_NODE = 20
RACY_STAT_WINDOW_NS = 20_000_000  # 20ms racy-git style mtime guard

# Node Type Enumeration
VALID_NODE_TYPES: Set[str] = {
    "file", "module", "concept", "decision", "thought", "task", "bug", "test",
}

# Node Status Enumeration
VALID_NODE_STATUSES: Set[str] = {
    "active", "stale", "superseded", "done",
}

# Edge Type Enumeration
VALID_EDGE_TYPES: Set[str] = {
    "imports", "depends_on", "implements", "tests", "caused_by",
    "fixes", "supersedes", "relates_to", "derived_from",
}

# Edge type proximity weights for GraphQueryEngine
EDGE_TYPE_WEIGHTS: Dict[str, float] = {
    "caused_by": 0.90,
    "fixes": 0.90,
    "tests": 0.85,
    "implements": 0.80,
    "depends_on": 0.80,
    "relates_to": 0.70,
    "derived_from": 0.70,
    "imports": 0.60,
    "supersedes": 0.20,
}

# Supported parse languages in config
DEFAULT_CONFIG_LANGUAGES: Dict[str, bool] = {
    "py": True, "js": True, "ts": True, "jsx": True,
    "tsx": True, "html": True, "php": True,
    "go": True, "rs": True, "java": True, "cs": True,
}

EXT_TO_LANG_KEY: Dict[str, str] = {
    "py": "py",
    "js": "js",
    "mjs": "js",
    "cjs": "js",
    "jsx": "jsx",
    "ts": "ts",
    "tsx": "tsx",
    "html": "html",
    "htm": "html",
    "php": "php",
    "go": "go",
    "rs": "rs",
    "java": "java",
    "cs": "cs",
}

KNOWN_BINARY_EXTS: Set[str] = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tiff", ".tif",
    ".mp3", ".mp4", ".mov", ".avi", ".webm", ".wav", ".ogg", ".flac",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".pdf", ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".dat", ".class", ".pyc", ".pyo",
    ".pyd", ".o", ".a", ".lib", ".obj", ".sqlite", ".db", ".wasm",
    ".jar", ".war", ".ear", ".parquet", ".pkl", ".npy", ".npz",
}

# Default globs ignored during directory scanning (note: bundle.js must NOT be ignored)
DEFAULT_IGNORE_GLOBS: List[str] = [
    "node_modules/**", ".git/**", "__pycache__/**", "*.pyc", ".brain/**",
    ".test_tmp/**", "*.lock",
    ".venv/**", "venv/**", "dist/**", "build/**", "target/**", ".next/**",
    ".pytest_cache/**", ".mypy_cache/**", ".ruff_cache/**", "vendor/**",
    "coverage/**", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "poetry.lock", "Cargo.lock", "*.min.js", "*.min.css", "*.map",
]

INSTRUCTION_DOC_PATHS: Set[str] = {
    "AGENTS.md",
    "GEMINI.md",
    ".github/copilot-instructions.md",
}

QUERY_STOPWORDS: Set[str] = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does",
    "for", "from", "get", "has", "have", "how", "i", "if", "in",
    "into", "is", "it", "its", "of", "on", "or", "our", "run",
    "set", "so", "that", "the", "their", "this", "to", "use", "using",
    "was", "we", "what", "when", "where", "which", "who", "why",
    "will", "with", "work", "works", "fix",
}

# Markers for injecting agent instructions into markdown files
BRAIN_START_MARKER_PREFIX = "<!-- BRAIN:START"
BRAIN_START_MARKER = "<!-- BRAIN:START — managed by project-brain, do not edit this block -->"
BRAIN_END_MARKER = "<!-- BRAIN:END -->"

# Fallback agent instruction block synchronized byte-for-byte with assets/agent-block.md
DEFAULT_AGENT_BLOCK = """<!-- BRAIN:START — managed by project-brain, do not edit this block -->
## Project Brain

**All commands:** `python {{BRAIN_PATH}} <command>`

1. **Start:** `wake "<task>" --budget 1800` (1-call sync+index+context; read `.brain/INDEX.md` only if no task or stale).
2. **Lookup:** `query "<keywords>" --budget 1500` or `context <path>` before opening raw/core files.
3. **Save:** persist edits, notes, and resolutions in one `batch` call (or `touch`/`note`/`resolve`).
4. **End:** `lint --fix`, then `digest`.
5. **Never** hand-edit `.brain/nodes.jsonl` or `.brain/edges.jsonl`.
<!-- BRAIN:END -->"""


# ============================================================================
# EXCEPTIONS
# ============================================================================

class BrainError(Exception):
    """Base exception for all project-brain errors."""


class BrainLockError(BrainError):
    """Raised when an error occurs during file locking operations."""


class BrainLockTimeoutError(BrainLockError):
    """Raised when acquiring a file lock times out."""


class BrainValidationError(BrainError):
    """Raised when entity schema or constraint validation fails."""


class BrainStorageError(BrainError):
    """Raised when I/O or storage integrity failures occur."""


class BrainConfigError(BrainError):
    """Raised when config.json is corrupted or invalid."""


# ============================================================================
# UTILITIES: TIMESTAMPS, SESSIONS, HASHES, PATHS, TOKENIZATION
# ============================================================================

def iso_now() -> str:
    """Return the current UTC timestamp formatted as ISO 8601 string."""
    return datetime.datetime.now(timezone.utc).isoformat()


def parse_timestamp_utc(value: Optional[str]) -> Optional[datetime.datetime]:
    """Parse an ISO-8601 string or numeric epoch (seconds or milliseconds) into UTC datetime."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        num = float(raw)
        if not math.isfinite(num):
            return None
        if abs(num) >= 1e11:
            num /= 1000.0
        return datetime.datetime.fromtimestamp(num, tz=timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass

    iso_str = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt
    except ValueError:
        return None


if sys.platform == "win32":
    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _KERNEL32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _KERNEL32.OpenProcess.restype = wintypes.HANDLE
    _KERNEL32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _KERNEL32.GetExitCodeProcess.restype = wintypes.BOOL
    _KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _KERNEL32.CloseHandle.restype = wintypes.BOOL
    _WIN32_STILL_ACTIVE = 259


def is_pid_alive(pid: int) -> bool:
    """Return whether a process PID appears to be alive on the current OS."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        if sys.platform == "win32":
            handle = _KERNEL32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                exit_code = wintypes.DWORD()
                if _KERNEL32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) == _WIN32_STILL_ACTIVE
                return True
            finally:
                _KERNEL32.CloseHandle(handle)
        os.kill(pid, 0)
        return True
    except (OSError, AttributeError):
        return False


def lock_owner_is_dead(lock_path: Path) -> bool:
    """Best-effort check for a lock file whose recorded active process is gone."""
    try:
        text = lock_path.read_text(encoding="utf-8")
    except OSError:
        return False
    if "released=1" in text:
        return False
    match = re.search(r"^pid=(\d+)$", text, re.MULTILINE)
    if not match:
        return False
    return not is_pid_alive(int(match.group(1)))


def generate_session_id() -> str:
    """Generate a unique session identifier per CLI invocation."""
    ts = datetime.datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    suffix = secrets.token_hex(4)
    return f"{ts}_{suffix}"


GLOBAL_SESSION_ID = generate_session_id()


def get_current_agent_name() -> str:
    """Determine the active agent identifier from environment or fallback."""
    return (
        os.environ.get("AGENT_NAME")
        or os.environ.get("AI_AGENT")
        or os.environ.get("USER")
        or os.environ.get("USERNAME")
        or "brain-agent"
    )


def compute_file_sha1(file_path: Path) -> str:
    """Compute the SHA-1 hexadecimal digest of a file on disk in 64 KiB chunks."""
    h = hashlib.sha1()
    try:
        with open(file_path, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()
    except OSError as err:
        raise BrainStorageError(f"Failed to read file for hash computation: {file_path} ({err})") from err


def is_binary_file(file_path: Path) -> bool:
    """Check if a file is binary via known extension fast-skip or null bytes."""
    if file_path.suffix.lower() in KNOWN_BINARY_EXTS:
        return True
    try:
        with open(file_path, "rb") as f:
            chunk = f.read(BINARY_CHECK_BYTES)
            return b"\x00" in chunk
    except OSError:
        return True


def should_skip_source_file(file_path: Path, size: Optional[int] = None) -> bool:
    """Skip binary assets and oversized generated files (>2 MiB) safely."""
    if file_path.suffix.lower() in KNOWN_BINARY_EXTS:
        return True
    try:
        if size is None:
            size = file_path.stat().st_size
        if size > MAX_TEXT_FILE_BYTES:
            return True
    except OSError:
        return True
    return is_binary_file(file_path)


def normalize_posix_path(path: Union[str, Path]) -> str:
    """Convert any path to a forward-slash normalized relative POSIX string."""
    return Path(path).as_posix()


def _rel_posix(file_path: Path, project_root: Path) -> str:
    """Resolve consistent relative POSIX path even across symlinked roots."""
    try:
        return file_path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return file_path.relative_to(project_root).as_posix()


def make_slug(title: str, max_words: int = 4) -> str:
    """Generate a URL-safe lowercase slug from the first N words of a title string."""
    words = title.strip().split()[:max_words]
    slug_tokens: List[str] = []
    for w in words:
        cleaned = re.sub(r"[^a-zA-Z0-9]+", "", w).lower()
        if cleaned:
            slug_tokens.append(cleaned)
    if not slug_tokens:
        slug_tokens = ["item"]
    return "-".join(slug_tokens)


def find_project_root(explicit_root: Optional[Union[str, Path]] = None) -> Path:
    """Detect the project root directory via explicit override, .git ancestor, or cwd."""
    if explicit_root:
        p = Path(explicit_root).resolve()
        if not p.exists() or not p.is_dir():
            raise BrainError(f"Specified project root directory does not exist or is not a directory: {explicit_root}")
        return p

    current = Path.cwd().resolve()
    for candidate in [current] + list(current.parents):
        if (candidate / ".git").exists():
            return candidate
    return current


def find_skill_dir() -> Path:
    """Detect the project-brain skill directory containing SKILL.md."""
    script_dir = Path(__file__).resolve().parent
    parent = script_dir.parent
    if (parent / "SKILL.md").exists():
        return parent
    if (script_dir / "SKILL.md").exists():
        return script_dir
    for ancestor in script_dir.parents:
        if (ancestor / "SKILL.md").exists():
            return ancestor
    return parent


_RE_CAMEL_1 = re.compile(r"([a-z0-9])([A-Z])")
_RE_CAMEL_2 = re.compile(r"([A-Z]+)([A-Z][a-z])")
_RE_ALNUM_CHUNKS = re.compile(r"[A-Za-z0-9]+")


def tokenize_identifier_aware(text: str, include_compound: bool = True) -> List[str]:
    """
    Tokenize text splitting camelCase, PascalCase, snake_case, kebab-case, and paths.
    Example: 'verifyJwtToken' -> ['verifyjwttoken', 'verify', 'jwt', 'token'].
    """
    if not text:
        return []
    tokens: List[str] = []
    for chunk in _RE_ALNUM_CHUNKS.findall(text):
        low = chunk.lower()
        split_str = _RE_CAMEL_2.sub(r"\1 \2", _RE_CAMEL_1.sub(r"\1 \2", chunk))
        sub_tokens = [s.lower() for s in split_str.split() if s]
        if include_compound and (len(sub_tokens) > 1 or not sub_tokens):
            tokens.append(low)
        tokens.extend(sub_tokens)
    return tokens


def _normalize_plural(tok: str) -> str:
    """Conservative plural normalization for tokens > 4 chars (e.g. webhooks -> webhook)."""
    if len(tok) > 4 and tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        return tok[:-1]
    return tok


# ============================================================================
# DATA MODELS: CONFIG, NODE, EDGE
# ============================================================================

@dataclasses.dataclass
class BrainConfig:
    """Project-level brain configuration loaded from .brain/config.json."""
    ignore_globs: List[str] = dataclasses.field(default_factory=lambda: list(DEFAULT_IGNORE_GLOBS))
    max_tokens: int = DEFAULT_MAX_TOKENS
    languages: Dict[str, bool] = dataclasses.field(default_factory=lambda: dict(DEFAULT_CONFIG_LANGUAGES))
    description: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "ignore_globs": self.ignore_globs,
            "max_tokens": self.max_tokens,
            "languages": self.languages,
            "schema_version": SCHEMA_VERSION,
        }
        if self.description:
            data["description"] = self.description
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> BrainConfig:
        schema_version = int(data.get("schema_version", 1))
        if schema_version > SCHEMA_VERSION:
            raise BrainConfigError(
                f"Unsupported config schema version {schema_version}; "
                f"this Brain-Net supports up to {SCHEMA_VERSION}. Upgrade Brain-Net."
            )
        merged_langs = dict(DEFAULT_CONFIG_LANGUAGES)
        raw_langs = data.get("languages")
        if isinstance(raw_langs, dict):
            merged_langs.update({str(k): bool(v) for k, v in raw_langs.items()})
        return cls(
            ignore_globs=list(data.get("ignore_globs", DEFAULT_IGNORE_GLOBS)),
            max_tokens=int(data.get("max_tokens", DEFAULT_MAX_TOKENS)),
            languages=merged_langs,
            description=data.get("description"),
        )


@dataclasses.dataclass
class Node:
    """
    Represents a knowledge node in the project-brain graph.
    Serialized as a single JSON object per line in `.brain/nodes.jsonl`.
    """
    id: str
    type: str
    title: str
    summary: str = ""
    path: Optional[str] = None
    sha1: Optional[str] = None
    tags: List[str] = dataclasses.field(default_factory=list)
    status: str = "active"
    needs_summary: bool = False
    created: str = dataclasses.field(default_factory=iso_now)
    updated: str = dataclasses.field(default_factory=iso_now)
    session_id: str = GLOBAL_SESSION_ID
    agent: str = dataclasses.field(default_factory=get_current_agent_name)
    symbols: List[str] = dataclasses.field(default_factory=list)
    summary_source: str = "manual"

    def validate(self) -> None:
        """Validate node fields against schema rules."""
        if not self.id or not isinstance(self.id, str):
            raise BrainValidationError("Node 'id' must be a non-empty string.")
        if self.type not in VALID_NODE_TYPES:
            raise BrainValidationError(
                f"Invalid node type '{self.type}'. Must be one of: {sorted(VALID_NODE_TYPES)}"
            )
        if not self.title or not isinstance(self.title, str):
            raise BrainValidationError("Node 'title' must be a non-empty string.")
        if self.status not in VALID_NODE_STATUSES:
            raise BrainValidationError(
                f"Invalid node status '{self.status}'. Must be one of: {sorted(VALID_NODE_STATUSES)}"
            )
        if len(self.summary) > MAX_SUMMARY_LENGTH:
            self.summary = self.summary[:MAX_SUMMARY_LENGTH]
        if self.summary_source not in ("manual", "auto"):
            self.summary_source = "manual"

    def to_dict(self) -> Dict[str, Any]:
        """Convert node to a dictionary formatted for JSON serialization."""
        self.validate()
        return {
            "agent": self.agent,
            "created": self.created,
            "id": self.id,
            "needs_summary": bool(self.needs_summary),
            "path": self.path,
            "schema_version": SCHEMA_VERSION,
            "session_id": self.session_id,
            "sha1": self.sha1,
            "status": self.status,
            "summary": self.summary,
            "summary_source": self.summary_source,
            "symbols": list(self.symbols[:MAX_SYMBOLS_PER_NODE]),
            "tags": list(self.tags),
            "title": self.title,
            "type": self.type,
            "updated": self.updated,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], default_agent: Optional[str] = None) -> Node:
        """Instantiate a Node from raw dictionary without eager default calls."""
        schema_version = int(data.get("schema_version", 1))
        if schema_version > SCHEMA_VERSION:
            raise BrainValidationError(
                f"Unsupported node schema version {schema_version}; "
                f"this Brain-Net supports up to {SCHEMA_VERSION}. Upgrade Brain-Net."
            )
        agent_val = data.get("agent")
        if not agent_val:
            agent_val = default_agent if default_agent is not None else get_current_agent_name()
        now_fallback = None
        created_val = data.get("created")
        if not created_val:
            now_fallback = iso_now()
            created_val = now_fallback
        updated_val = data.get("updated")
        if not updated_val:
            updated_val = now_fallback or iso_now()
        raw_symbols = data.get("symbols") or []
        symbols = [str(s)[:80] for s in raw_symbols if s][:MAX_SYMBOLS_PER_NODE]
        raw_src = str(data.get("summary_source") or "manual")
        if raw_src not in ("manual", "auto"):
            raw_src = "manual"
        return cls(
            id=str(data.get("id", "")),
            type=str(data.get("type", "concept")),
            title=str(data.get("title", "")),
            summary=str(data.get("summary", "")),
            path=data.get("path"),
            sha1=data.get("sha1"),
            tags=list(data.get("tags") or []),
            status=str(data.get("status", "active")),
            needs_summary=bool(data.get("needs_summary", False)),
            created=str(created_val),
            updated=str(updated_val),
            session_id=str(data.get("session_id") or GLOBAL_SESSION_ID),
            agent=str(agent_val),
            symbols=symbols,
            summary_source=raw_src,
        )


@dataclasses.dataclass
class Edge:
    """
    Represents a directed relationship between two nodes in project-brain.
    Serialized as a single JSON object per line in `.brain/edges.jsonl`.
    """
    src: str
    dst: str
    type: str
    weight: float = 1.0
    note: str = ""
    created: str = dataclasses.field(default_factory=iso_now)
    deleted: bool = False

    def validate(self) -> None:
        """Validate edge fields against schema rules."""
        if not self.src or not isinstance(self.src, str):
            raise BrainValidationError("Edge 'src' must be a non-empty string.")
        if not self.dst or not isinstance(self.dst, str):
            raise BrainValidationError("Edge 'dst' must be a non-empty string.")
        if self.type not in VALID_EDGE_TYPES:
            raise BrainValidationError(
                f"Invalid edge type '{self.type}'. Must be one of: {sorted(VALID_EDGE_TYPES)}"
            )
        try:
            self.weight = float(self.weight)
        except (ValueError, TypeError) as err:
            raise BrainValidationError(f"Edge 'weight' must be a float: {err}") from err
        if not (0.0 <= self.weight <= 1.0):
            raise BrainValidationError("Edge 'weight' must be in range [0.0, 1.0].")

    @property
    def key(self) -> Tuple[str, str, str]:
        """Unique deduplication key for this edge."""
        return (self.src, self.dst, self.type)

    def to_dict(self) -> Dict[str, Any]:
        """Convert edge to a dictionary formatted for JSON serialization."""
        self.validate()
        res: Dict[str, Any] = {
            "created": self.created,
            "dst": self.dst,
            "note": self.note,
            "schema_version": SCHEMA_VERSION,
            "src": self.src,
            "type": self.type,
            "weight": round(self.weight, 4),
        }
        if self.deleted:
            res["deleted"] = True
        return res

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Edge:
        """Instantiate an Edge from raw dictionary."""
        schema_version = int(data.get("schema_version", 1))
        if schema_version > SCHEMA_VERSION:
            raise BrainValidationError(
                f"Unsupported edge schema version {schema_version}; "
                f"this Brain-Net supports up to {SCHEMA_VERSION}. Upgrade Brain-Net."
            )
        return cls(
            src=str(data.get("src", "")),
            dst=str(data.get("dst", "")),
            type=str(data.get("type", "relates_to")),
            weight=float(data.get("weight", 1.0)),
            note=str(data.get("note", "")),
            created=str(data.get("created") or iso_now()),
            deleted=bool(data.get("deleted", False)),
        )


# ============================================================================
# CROSS-PLATFORM FILE LOCKING
# ============================================================================

class FileLock:
    """
    Cross-platform file locking context manager with timeout and stale lock detection.
    - Unix: Uses fcntl.flock(fd, LOCK_EX|LOCK_SH | LOCK_NB)
    - Windows: Uses msvcrt.locking(fd, LK_NBLCK, 1)
    - Pure reads (`shared=True`) avoid rewriting lockfile metadata when lockfile exists.
    - Lock files are retained on disk after release to preserve inode synchronization.
    """

    def __init__(
        self,
        lock_path: Path,
        timeout: float = DEFAULT_LOCK_TIMEOUT,
        stale_age: float = DEFAULT_STALE_LOCK_AGE,
        shared: bool = False,
    ) -> None:
        self.lock_path = lock_path.resolve()
        self.timeout = float(timeout)
        self.stale_age = float(stale_age)
        self.shared = bool(shared)
        self._file_obj: Optional[Any] = None
        self._fd: Optional[int] = None
        self._is_locked: bool = False

    def acquire(self) -> None:
        """Attempt to acquire the file lock within the specified timeout."""
        start_time = time.time()
        warned_stale = False
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)

        while True:
            if not self.shared and self.lock_path.exists():
                try:
                    stat_info = self.lock_path.stat()
                    age = time.time() - stat_info.st_mtime
                    if age > self.stale_age and not warned_stale:
                        sys.stderr.write(
                            f"[brain warning] Stale lock detected at {self.lock_path} "
                            f"(age: {age:.1f}s > {self.stale_age:.1f}s). "
                            "Waiting for the OS lock; the lock file will not be removed.\n"
                        )
                        warned_stale = True
                except OSError:
                    pass

            f = None
            try:
                if self.shared and self.lock_path.exists():
                    mode = "r+b" if sys.platform == "win32" else "rb"
                else:
                    mode = "a+b"
                f = open(self.lock_path, mode)
                fd = f.fileno()

                if sys.platform == "win32":
                    f.seek(0, os.SEEK_END)
                    existing_size = f.tell()
                    if existing_size == 0:
                        f.write(b"released=1\n")
                        f.flush()
                    f.seek(0)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    existing_size = self.lock_path.stat().st_size if self.lock_path.exists() else 0
                    flag = fcntl.LOCK_SH if self.shared else fcntl.LOCK_EX
                    fcntl.flock(fd, flag | fcntl.LOCK_NB)

                self._file_obj = f
                self._fd = fd
                self._is_locked = True

                # Only write PID/time on write acquisitions (or when initializing an empty file)
                if not self.shared:
                    try:
                        f.seek(0)
                        f.truncate()
                        metadata = f"pid={os.getpid()}\ntime={iso_now()}\n".encode("utf-8")
                        f.write(metadata)
                        f.flush()
                    except OSError:
                        pass
                return

            except (BlockingIOError, OSError, PermissionError):
                if f is not None:
                    try:
                        f.close()
                    except OSError:
                        pass

                if (time.time() - start_time) >= self.timeout:
                    raise BrainLockTimeoutError(
                        f"Failed to acquire file lock '{self.lock_path}' within {self.timeout}s."
                    )
                time.sleep(0.05)

    def release(self) -> None:
        """Release OS advisory lock while keeping lockfile intact on disk."""
        if not self._is_locked:
            return

        try:
            if self._file_obj is not None and self._fd is not None:
                if not self.shared:
                    try:
                        self._file_obj.seek(0)
                        self._file_obj.truncate()
                        self._file_obj.write(f"released=1\ntime={iso_now()}\n".encode("utf-8"))
                        self._file_obj.flush()
                    except OSError:
                        pass
                try:
                    if sys.platform == "win32":
                        self._file_obj.seek(0)
                        msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(self._fd, fcntl.LOCK_UN)
                except OSError:
                    pass

                try:
                    self._file_obj.close()
                except OSError:
                    pass

        finally:
            self._file_obj = None
            self._fd = None
            self._is_locked = False

    def __enter__(self) -> FileLock:
        self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.release()


# ============================================================================
# ATOMIC FILE I/O & STORAGE MANAGER
# ============================================================================

def atomic_write_text(target_path: Path, content: str, *, sync: bool = True) -> None:
    """Atomically write UTF-8 text content via temp file + optional fsync + os.replace()."""
    target_path = target_path.resolve()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_name = f".{target_path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}"
    temp_path = target_path.parent / temp_name

    try:
        with open(temp_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
            if sync:
                f.flush()
                os.fsync(f.fileno())
        os.replace(temp_path, target_path)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def atomic_write_jsonl(target_path: Path, records: Iterable[Dict[str, Any]]) -> None:
    """Atomically serialize records as sorted-key JSONL."""
    lines = [json.dumps(rec, sort_keys=True) + "\n" for rec in records]
    atomic_write_text(target_path, "".join(lines))


def _file_sig(path: Path) -> Optional[List[int]]:
    """Return [st_mtime_ns, st_size] for cache validation, or None if missing."""
    try:
        st = path.stat()
        return [int(st.st_mtime_ns), int(st.st_size)]
    except OSError:
        return None


class BrainStorage:
    """
    Manages persistent JSONL storage in `.brain/` with file locking,
    append-only writing, atomic updates, bloat-aware compaction, and
    disposable metadata-only `.brain/.cache.json` acceleration.
    """

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root.resolve()
        self.brain_dir = self.project_root / ".brain"
        self.nodes_path = self.brain_dir / "nodes.jsonl"
        self.edges_path = self.brain_dir / "edges.jsonl"
        self.config_path = self.brain_dir / "config.json"
        self.index_path = self.brain_dir / "INDEX.md"
        self.cache_path = self.brain_dir / ".cache.json"
        self.nodes_lock_path = self.brain_dir / ".nodes.lock"
        self.edges_lock_path = self.brain_dir / ".edges.lock"
        self.cache_lock_path = self.brain_dir / ".cache.lock"

    def ensure_brain_dir(self) -> None:
        """Create the .brain directory if it does not already exist."""
        self.brain_dir.mkdir(parents=True, exist_ok=True)

    def load_config(self) -> BrainConfig:
        """Load project configuration or return default configuration."""
        if not self.config_path.exists():
            return BrainConfig()
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return BrainConfig.from_dict(data)
        except Exception as err:
            raise BrainConfigError(f"Error parsing {self.config_path}: {err}") from err

    def save_config(self, config: BrainConfig) -> None:
        """Atomically persist configuration to .brain/config.json."""
        self.ensure_brain_dir()
        text = json.dumps(config.to_dict(), indent=2, sort_keys=True) + "\n"
        atomic_write_text(self.config_path, text)

    def load_cache(self) -> Optional[Dict[str, Any]]:
        """Load disposable metadata-only .brain/.cache.json safely, returning None on miss/corruption."""
        if not self.cache_path.is_file():
            return None
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and int(data.get("schema_version", 0)) == SCHEMA_VERSION:
                return data
        except Exception:
            return None
        return None

    def _save_cache_best_effort(self, cache_data: Dict[str, Any]) -> None:
        """Persist disposable metadata-only .cache.json atomically without os.fsync."""
        try:
            self.ensure_brain_dir()
            for legacy_key in ("nodes", "edges", "bm25", "adj_out", "adj_in"):
                cache_data.pop(legacy_key, None)
            cache_data["schema_version"] = SCHEMA_VERSION
            cache_data["brain_version"] = VERSION
            cache_data["cache_built_ns"] = time.time_ns()
            payload = json.dumps(cache_data, separators=(",", ":"))
            atomic_write_text(self.cache_path, payload, sync=False)
        except Exception:
            pass

    def update_cache_parts(
        self,
        *,
        nodes_sig: Optional[List[int]] = None,
        nodes_raw_lines: Optional[int] = None,
        nodes_unique: Optional[int] = None,
        edges_sig: Optional[List[int]] = None,
        edges_raw_lines: Optional[int] = None,
        edges_unique: Optional[int] = None,
        file_stats: Optional[Dict[str, List[Any]]] = None,
    ) -> None:
        """Merge lightweight metadata segments into .cache.json under a short cache lock."""
        try:
            self.ensure_brain_dir()
            with FileLock(self.cache_lock_path, timeout=0.5):
                cur = self.load_cache() or {}
                for legacy_key in ("nodes", "edges", "bm25", "adj_out", "adj_in"):
                    cur.pop(legacy_key, None)
                if nodes_sig is not None:
                    disk_nodes_sig = _file_sig(self.nodes_path)
                    if disk_nodes_sig is None or disk_nodes_sig == nodes_sig:
                        cur["nodes_sig"] = nodes_sig
                        if nodes_raw_lines is not None:
                            cur["nodes_raw_lines"] = int(nodes_raw_lines)
                        if nodes_unique is not None:
                            cur["nodes_unique"] = int(nodes_unique)
                if edges_sig is not None:
                    disk_edges_sig = _file_sig(self.edges_path)
                    if disk_edges_sig is None or disk_edges_sig == edges_sig:
                        cur["edges_sig"] = edges_sig
                        if edges_raw_lines is not None:
                            cur["edges_raw_lines"] = int(edges_raw_lines)
                        if edges_unique is not None:
                            cur["edges_unique"] = int(edges_unique)
                if file_stats is not None:
                    cur["file_stats"] = file_stats
                self._save_cache_best_effort(cur)
        except Exception:
            pass

    def _parse_nodes_unlocked(self) -> Tuple[Dict[str, Node], int]:
        """Parse nodes.jsonl directly, returning (node_map, raw_nonempty_line_count)."""
        nodes: Dict[str, Node] = {}
        raw_lines = 0
        default_agent = get_current_agent_name()
        with open(self.nodes_path, "r", encoding="utf-8") as f:
            for line_num, line in enumerate(f, start=1):
                s = line.strip()
                if not s:
                    continue
                raw_lines += 1
                try:
                    record = json.loads(s)
                    node = Node.from_dict(record, default_agent=default_agent)
                    nodes[node.id] = node
                except Exception as err:
                    sys.stderr.write(
                        f"[brain warning] Failed to parse node at line {line_num} in {self.nodes_path}: {err}\n"
                    )
        return nodes, raw_lines

    def _parse_edges_unlocked(self) -> Tuple[List[Edge], int]:
        """Parse edges.jsonl directly, returning (active_edges, raw_nonempty_line_count)."""
        edge_map: Dict[Tuple[str, str, str], Edge] = {}
        raw_lines = 0
        with open(self.edges_path, "r", encoding="utf-8") as f:
            for line_num, line in enumerate(f, start=1):
                s = line.strip()
                if not s:
                    continue
                raw_lines += 1
                try:
                    record = json.loads(s)
                    edge = Edge.from_dict(record)
                    if edge.deleted:
                        edge_map.pop(edge.key, None)
                    else:
                        edge_map[edge.key] = edge
                except Exception as err:
                    sys.stderr.write(
                        f"[brain warning] Failed to parse edge at line {line_num} in {self.edges_path}: {err}\n"
                    )
        return list(edge_map.values()), raw_lines

    def read_nodes(self) -> Dict[str, Node]:
        """
        Read all nodes directly from nodes.jsonl under a shared lock without
        mutating lock metadata or .cache.json.
        Rule: Latest record by id wins (append-only format).
        """
        if not self.nodes_path.exists():
            return {}

        with FileLock(self.nodes_lock_path, shared=True):
            nodes, _ = self._parse_nodes_unlocked()
        return nodes

    def read_edges(self) -> List[Edge]:
        """
        Read all active edges directly from edges.jsonl under a shared lock without
        mutating lock metadata or .cache.json.
        Rule: Latest record by (src, dst, type) wins; deleted tombstones excluded.
        """
        if not self.edges_path.exists():
            return []

        with FileLock(self.edges_lock_path, shared=True):
            edges, _ = self._parse_edges_unlocked()
        return edges

    def read_edge_tombstones_since(self, since_dt: datetime.datetime) -> List[Dict[str, Any]]:
        """Read edge tombstone records created at or after `since_dt` (for viewer polls)."""
        if not self.edges_path.exists():
            return []
        tombstones: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        with FileLock(self.edges_lock_path, shared=True):
            with open(self.edges_path, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if not s:
                        continue
                    try:
                        rec = json.loads(s)
                        key = (str(rec.get("src", "")), str(rec.get("dst", "")), str(rec.get("type", "")))
                        if rec.get("deleted"):
                            dt = parse_timestamp_utc(rec.get("created"))
                            if dt is not None and dt >= since_dt:
                                tombstones[key] = rec
                            else:
                                tombstones.pop(key, None)
                        else:
                            tombstones.pop(key, None)
                    except Exception:
                        continue
        return list(tombstones.values())

    def append_node(self, node: Node) -> None:
        """Append a single node record to nodes.jsonl under lock."""
        self.append_nodes([node])

    def append_nodes(self, nodes: List[Node]) -> None:
        """Append node records inside lock with O(1) cached counters; compact ONLY on genuine bloat."""
        if not nodes:
            return
        self.ensure_brain_dir()
        serialized = [json.dumps(n.to_dict(), sort_keys=True) + "\n" for n in nodes]

        new_raw_lines = 0
        unique_count = 0
        post_sig: Optional[List[int]] = None

        with FileLock(self.nodes_lock_path):
            pre_sig = _file_sig(self.nodes_path)
            cache = self.load_cache()
            cache_valid = (
                cache is not None
                and pre_sig is not None
                and cache.get("nodes_sig") == pre_sig
                and isinstance(cache.get("nodes_raw_lines"), int)
                and isinstance(cache.get("nodes_unique"), int)
            )

            with open(self.nodes_path, "a", encoding="utf-8", newline="\n") as f:
                f.writelines(serialized)
                f.flush()
                os.fsync(f.fileno())

            post_sig = _file_sig(self.nodes_path)

            if cache_valid and cache is not None:
                new_raw_lines = int(cache["nodes_raw_lines"]) + len(nodes)
                unique_count = int(cache["nodes_unique"])
            elif pre_sig is None or pre_sig[1] == 0:
                new_raw_lines = len(nodes)
                unique_count = len({n.id for n in nodes})
            else:
                nodes_map, new_raw_lines = self._parse_nodes_unlocked()
                unique_count = len(nodes_map)
                est_dup = new_raw_lines - unique_count
                est_bloat = new_raw_lines / max(1, unique_count)
                if new_raw_lines > COMPACT_THRESHOLD and (est_bloat >= COMPACT_BLOAT_RATIO or est_dup >= COMPACT_EXCESS_LINES):
                    _, sorted_nodes = self._compact_nodes_locked()
                    unique_count = len(sorted_nodes)
                    new_raw_lines = unique_count
                    post_sig = _file_sig(self.nodes_path)

            if cache_valid or pre_sig is None or pre_sig[1] == 0:
                dup_lines = new_raw_lines - unique_count
                bloat_ratio = new_raw_lines / max(1, unique_count)
                if new_raw_lines > COMPACT_THRESHOLD and (bloat_ratio >= COMPACT_BLOAT_RATIO or dup_lines >= COMPACT_EXCESS_LINES):
                    # Re-parse exact JSONL only when compaction might trigger (if we used O(1) cache)
                    if cache_valid:
                        nodes_map, new_raw_lines = self._parse_nodes_unlocked()
                        unique_count = len(nodes_map)
                        dup_lines = new_raw_lines - unique_count
                        bloat_ratio = new_raw_lines / max(1, unique_count)
                    if new_raw_lines > COMPACT_THRESHOLD and (bloat_ratio >= COMPACT_BLOAT_RATIO or dup_lines >= COMPACT_EXCESS_LINES):
                        _, sorted_nodes = self._compact_nodes_locked()
                        unique_count = len(sorted_nodes)
                        new_raw_lines = unique_count
                        post_sig = _file_sig(self.nodes_path)

        if post_sig is not None:
            self.update_cache_parts(
                nodes_sig=post_sig,
                nodes_raw_lines=new_raw_lines,
                nodes_unique=unique_count,
            )

    def append_edge(self, edge: Edge) -> None:
        """Append a single edge record to edges.jsonl under lock."""
        self.append_edges([edge])

    def append_edges(self, edges: List[Edge]) -> None:
        """Append edge records inside lock with O(1) cached counters; compact ONLY on genuine bloat."""
        if not edges:
            return
        self.ensure_brain_dir()
        serialized = [json.dumps(e.to_dict(), sort_keys=True) + "\n" for e in edges]

        new_raw_lines = 0
        unique_count = 0
        post_sig: Optional[List[int]] = None

        with FileLock(self.edges_lock_path):
            pre_sig = _file_sig(self.edges_path)
            cache = self.load_cache()
            cache_valid = (
                cache is not None
                and pre_sig is not None
                and cache.get("edges_sig") == pre_sig
                and isinstance(cache.get("edges_raw_lines"), int)
                and isinstance(cache.get("edges_unique"), int)
            )

            with open(self.edges_path, "a", encoding="utf-8", newline="\n") as f:
                f.writelines(serialized)
                f.flush()
                os.fsync(f.fileno())

            post_sig = _file_sig(self.edges_path)

            if cache_valid and cache is not None:
                new_raw_lines = int(cache["edges_raw_lines"]) + len(edges)
                deleted_in_batch = sum(1 for e in edges if e.deleted)
                unique_count = max(0, int(cache["edges_unique"]) - deleted_in_batch)
            elif pre_sig is None or pre_sig[1] == 0:
                edge_map_init: Dict[Tuple[str, str, str], Edge] = {}
                for e in edges:
                    if e.deleted:
                        edge_map_init.pop(e.key, None)
                    else:
                        edge_map_init[e.key] = e
                new_raw_lines = len(edges)
                unique_count = len(edge_map_init)
            else:
                edges_list, new_raw_lines = self._parse_edges_unlocked()
                unique_count = len(edges_list)
                excess_lines = new_raw_lines - unique_count
                bloat_ratio = new_raw_lines / max(1, unique_count)
                if new_raw_lines > COMPACT_THRESHOLD and (bloat_ratio >= COMPACT_BLOAT_RATIO or excess_lines >= COMPACT_EXCESS_LINES):
                    _, sorted_edges = self._compact_edges_locked()
                    unique_count = len(sorted_edges)
                    new_raw_lines = unique_count
                    post_sig = _file_sig(self.edges_path)

            if cache_valid or pre_sig is None or pre_sig[1] == 0:
                excess_lines = new_raw_lines - unique_count
                bloat_ratio = new_raw_lines / max(1, unique_count)
                if new_raw_lines > COMPACT_THRESHOLD and (bloat_ratio >= COMPACT_BLOAT_RATIO or excess_lines >= COMPACT_EXCESS_LINES):
                    if cache_valid:
                        edges_list, new_raw_lines = self._parse_edges_unlocked()
                        unique_count = len(edges_list)
                        excess_lines = new_raw_lines - unique_count
                        bloat_ratio = new_raw_lines / max(1, unique_count)
                    if new_raw_lines > COMPACT_THRESHOLD and (bloat_ratio >= COMPACT_BLOAT_RATIO or excess_lines >= COMPACT_EXCESS_LINES):
                        _, sorted_edges = self._compact_edges_locked()
                        unique_count = len(sorted_edges)
                        new_raw_lines = unique_count
                        post_sig = _file_sig(self.edges_path)

        if post_sig is not None:
            self.update_cache_parts(
                edges_sig=post_sig,
                edges_raw_lines=new_raw_lines,
                edges_unique=unique_count,
            )

    def _compact_nodes_locked(self) -> Tuple[int, List[Node]]:
        """Compact nodes.jsonl while caller already holds nodes_lock_path."""
        nodes_before = 0
        node_map: Dict[str, Node] = {}
        default_agent = get_current_agent_name()
        if self.nodes_path.exists():
            with open(self.nodes_path, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if s:
                        nodes_before += 1
                        try:
                            n = Node.from_dict(json.loads(s), default_agent=default_agent)
                            node_map[n.id] = n
                        except Exception as err:
                            sys.stderr.write(
                                f"[brain warning] Compact skipped invalid node at line "
                                f"{nodes_before} in {self.nodes_path}: {err}\n"
                            )
        sorted_nodes = sorted(node_map.values(), key=lambda n: n.id)
        atomic_write_jsonl(self.nodes_path, [n.to_dict() for n in sorted_nodes])
        return nodes_before, sorted_nodes

    def _compact_edges_locked(self) -> Tuple[int, List[Edge]]:
        """Compact edges.jsonl while caller already holds edges_lock_path."""
        edges_before = 0
        edge_map: Dict[Tuple[str, str, str], Edge] = {}
        if self.edges_path.exists():
            with open(self.edges_path, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if s:
                        edges_before += 1
                        try:
                            e = Edge.from_dict(json.loads(s))
                            if e.deleted:
                                edge_map.pop(e.key, None)
                            else:
                                edge_map[e.key] = e
                        except Exception as err:
                            sys.stderr.write(
                                f"[brain warning] Compact skipped invalid edge at line "
                                f"{edges_before} in {self.edges_path}: {err}\n"
                            )
        sorted_edges = sorted(edge_map.values(), key=lambda e: (e.src, e.dst, e.type))
        atomic_write_jsonl(self.edges_path, [e.to_dict() for e in sorted_edges])
        return edges_before, sorted_edges

    def compact(self) -> Dict[str, int]:
        """Merge and deduplicate nodes and edges JSONL files atomically."""
        self.ensure_brain_dir()
        with FileLock(self.nodes_lock_path):
            with FileLock(self.edges_lock_path):
                nodes_before, sorted_nodes = self._compact_nodes_locked()
                edges_before, sorted_edges = self._compact_edges_locked()
                nodes_sig = _file_sig(self.nodes_path)
                edges_sig = _file_sig(self.edges_path)

        self.update_cache_parts(
            nodes_sig=nodes_sig,
            nodes_raw_lines=len(sorted_nodes),
            nodes_unique=len(sorted_nodes),
            edges_sig=edges_sig,
            edges_raw_lines=len(sorted_edges),
            edges_unique=len(sorted_edges),
        )
        return {
            "nodes_before": nodes_before,
            "nodes_after": len(sorted_nodes),
            "edges_before": edges_before,
            "edges_after": len(sorted_edges),
        }


# ============================================================================
# GITIGNORE & PATH PATTERN MATCHER
# ============================================================================

class GitIgnoreRule:
    """Represents a single parsed .gitignore or ignore_glob pattern."""

    def __init__(self, raw_pattern: str, base_prefix: str = "") -> None:
        self.raw_pattern = raw_pattern.strip()
        self.base_prefix = base_prefix.strip("/")
        self.is_negation = False
        self.dir_only = False
        self.regex: Optional[re.Pattern[str]] = None
        self.simple_dir_name: Optional[str] = None
        self.simple_ext: Optional[str] = None
        self._parse()

    def _parse(self) -> None:
        pattern = self.raw_pattern
        if pattern.startswith("!"):
            self.is_negation = True
            pattern = pattern[1:]

        pattern = pattern.replace("\\", "/")
        anchored = pattern.startswith("/")
        if anchored:
            pattern = pattern[1:]

        if pattern.endswith("/**"):
            # Bare "node_modules/**" or ".test_tmp/**" should ignore at ANY depth;
            # only anchor if another '/' remains in the stem (e.g. "packages/web/**").
            stem = pattern[:-3]
            self.dir_only = True
            pattern = stem
        elif pattern.endswith("/"):
            self.dir_only = True
            pattern = pattern[:-1]

        # Track O(1) fast-skip hints for un-negated root rules
        if not self.is_negation and not self.base_prefix and not anchored and "/" not in pattern:
            if self.dir_only and not any(ch in pattern for ch in "*?[]"):
                self.simple_dir_name = pattern.lower()
            elif not self.dir_only and pattern.startswith("*.") and not any(ch in pattern[2:] for ch in "*?[]/"):
                self.simple_ext = pattern[1:].lower()

        self.regex = self._pattern_to_regex(pattern, anchored=anchored, dir_only=self.dir_only)

    @staticmethod
    def _pattern_to_regex(pattern: str, *, anchored: bool = False, dir_only: bool = False) -> re.Pattern[str]:
        i = 0
        regex_parts: List[str] = []
        while i < len(pattern):
            char = pattern[i]
            if char == "*":
                if i + 1 < len(pattern) and pattern[i + 1] == "*":
                    i += 2
                    if i < len(pattern) and pattern[i] == "/":
                        regex_parts.append("(?:[^/]+/)*")
                        i += 1
                    else:
                        regex_parts.append(".*")
                    continue
                regex_parts.append("[^/]*")
            elif char == "?":
                regex_parts.append("[^/]")
            elif char == "[":
                end = pattern.find("]", i + 1)
                if end != -1:
                    cls_body = pattern[i + 1:end]
                    if cls_body.startswith("!"):
                        cls_body = "^" + cls_body[1:]
                    regex_parts.append(f"[{cls_body}]")
                    i = end
                else:
                    regex_parts.append(r"\[")
            else:
                regex_parts.append(re.escape(char))
            i += 1

        full_regex = "".join(regex_parts)
        is_anchored = anchored or ("/" in pattern)
        prefix = "^" if is_anchored else "(?:^|/)"
        if dir_only:
            # Matches directory itself (when is_dir=True) or any descendant path inside it
            final_regex = f"{prefix}{full_regex}(?:/.*)?$"
        else:
            final_regex = f"{prefix}{full_regex}(?:/.*)?$"
        return re.compile(final_regex, re.IGNORECASE)

    def matches(self, rel_path: str, is_dir: bool = False) -> bool:
        """Check if relative path matches this rule."""
        clean_path = rel_path.strip("/")
        if self.base_prefix:
            if clean_path == self.base_prefix:
                return False
            if not clean_path.startswith(self.base_prefix + "/"):
                return False
            clean_path = clean_path[len(self.base_prefix) + 1:]

        if self.dir_only and not is_dir and not rel_path.endswith("/"):
            # If testing a file path like "build/app.py", match only if a directory
            # component matches (i.e. there is a '/' after the matched dir segment).
            if "/" not in clean_path:
                return False
            parent_part = clean_path.rsplit("/", 1)[0]
            return bool(self.regex and self.regex.search(parent_part))

        return bool(self.regex and self.regex.search(clean_path))


class GitIgnoreMatcher:
    """
    Evaluates file and directory paths against root & nested .gitignore patterns
    and project-brain config ignore_globs, using os.scandir and O(1) directory fast-skips.
    """

    def __init__(self, project_root: Path, extra_globs: Optional[List[str]] = None) -> None:
        self.project_root = project_root.resolve()
        self.rules: List[GitIgnoreRule] = []
        self._has_negation: bool = False
        self._fast_skip_dirs: Set[str] = set()
        self._fast_skip_exts: Set[str] = set()
        self._load_defaults()
        self._load_gitignore_file(self.project_root / ".gitignore", base_prefix="")
        if extra_globs:
            for g in extra_globs:
                self.add_pattern(g)

    def _load_defaults(self) -> None:
        self.add_pattern(".git/**")
        self.add_pattern(".brain/**")

    def _load_gitignore_file(self, gi_path: Path, base_prefix: str) -> List[GitIgnoreRule]:
        added: List[GitIgnoreRule] = []
        if not gi_path.is_file():
            return added
        try:
            with open(gi_path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    added.append(self.add_pattern(line, base_prefix=base_prefix))
        except OSError as err:
            if not base_prefix:
                raise BrainStorageError(f"Could not read {gi_path}: {err}") from err
        return added

    def add_pattern(self, pattern: str, base_prefix: str = "") -> GitIgnoreRule:
        """Add an ignore pattern optionally scoped to a subdirectory."""
        rule = GitIgnoreRule(pattern, base_prefix=base_prefix)
        self.rules.append(rule)
        if rule.is_negation:
            self._has_negation = True
            self._fast_skip_dirs.clear()
            self._fast_skip_exts.clear()
        elif not self._has_negation:
            if rule.simple_dir_name:
                self._fast_skip_dirs.add(rule.simple_dir_name)
            if rule.simple_ext:
                self._fast_skip_exts.add(rule.simple_ext)
        return rule

    def _is_ignored_rel(self, rel_path: str, is_dir: bool, rules: Sequence[GitIgnoreRule]) -> bool:
        ignored = False
        for rule in rules:
            if rule.matches(rel_path, is_dir=is_dir):
                ignored = not rule.is_negation
        return ignored

    def is_ignored(self, path: Union[str, Path], is_dir: bool = False) -> bool:
        """Check whether a path relative to project_root is ignored."""
        p = Path(path)
        if p.is_absolute():
            try:
                rel_path = p.relative_to(self.project_root).as_posix()
            except ValueError:
                rel_path = p.as_posix()
        else:
            rel_path = p.as_posix()

        return self._is_ignored_rel(rel_path, is_dir=is_dir, rules=self.rules)

    def _load_nested_rules(self, dir_path: Path, rel_dir: str) -> List[GitIgnoreRule]:
        gi_path = dir_path / ".gitignore"
        if not gi_path.is_file():
            return []
        nested: List[GitIgnoreRule] = []
        try:
            with open(gi_path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    s = line.strip()
                    if not s or s.startswith("#"):
                        continue
                    nested.append(GitIgnoreRule(s, base_prefix=rel_dir))
        except OSError:
            pass
        return nested

    def walk_project_files_with_stat(self) -> Generator[Tuple[str, Path, os.stat_result], None, None]:
        """
        Walk project filesystem tree using os.scandir with O(1) directory pruning
        and scoped nested .gitignore support. Yields (rel_posix, Path, stat_result).
        """
        stack: List[Tuple[Path, str, List[GitIgnoreRule], bool]] = [
            (self.project_root, "", list(self.rules), self._has_negation)
        ]

        while stack:
            curr_dir, rel_dir, active_rules, has_neg = stack.pop()
            try:
                entries = list(os.scandir(curr_dir))
            except OSError:
                continue

            # Check for nested .gitignore in subdirectories
            if rel_dir:
                for entry in entries:
                    if entry.name == ".gitignore" and entry.is_file(follow_symlinks=False):
                        nested = self._load_nested_rules(curr_dir, rel_dir)
                        if nested:
                            active_rules = active_rules + nested
                            has_neg = has_neg or any(r.is_negation for r in nested)
                        break

            subdirs: List[Tuple[Path, str, List[GitIgnoreRule], bool]] = []
            for entry in entries:
                name = entry.name
                name_low = name.lower()
                rel_path = f"{rel_dir}/{name}" if rel_dir else name

                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue

                if is_dir:
                    if not has_neg and name_low in self._fast_skip_dirs:
                        continue
                    if not self._is_ignored_rel(rel_path, is_dir=True, rules=active_rules):
                        subdirs.append((Path(entry.path), rel_path, active_rules, has_neg))
                else:
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    if not has_neg and self._fast_skip_exts:
                        dot_idx = name_low.rfind(".")
                        if dot_idx != -1 and name_low[dot_idx:] in self._fast_skip_exts:
                            continue
                    if not self._is_ignored_rel(rel_path, is_dir=False, rules=active_rules):
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        yield rel_path, Path(entry.path), st

            if subdirs:
                subdirs.reverse()
                stack.extend(subdirs)

    def walk_project_files(self) -> Generator[Path, None, None]:
        """Walk project filesystem tree yielding non-ignored file Path objects."""
        for _, file_path, _ in self.walk_project_files_with_stat():
            yield file_path


# ============================================================================
# LANGUAGE IMPORT EXTRACTORS & SYMBOL EXTRACTORS
# ============================================================================

def _strip_rel_prefix(raw: str) -> str:
    """Normalize a relative POSIX path, stripping leading '/' and './' prefixes without harming dotfiles."""
    s = raw.replace("\\", "/")
    while s.startswith("./") or s.startswith("/"):
        s = s[2:] if s.startswith("./") else s[1:]
    if not s or s == ".":
        return ""
    return PurePosixPath(s).as_posix()


def _resolve_candidate_path(
    cand_rel: str,
    project_root: Path,
    proj_resolved: Path,
    known_files: Optional[Set[str]],
) -> Optional[str]:
    """Check whether relative POSIX candidate exists via O(1) known_files or disk stat."""
    clean_rel = _strip_rel_prefix(cand_rel)
    if known_files is not None:
        return f"file:{clean_rel}" if clean_rel in known_files else None
    cand = (project_root / clean_rel).resolve()
    if cand.is_file():
        try:
            rel = cand.relative_to(proj_resolved).as_posix()
            return f"file:{rel}"
        except ValueError:
            return None
    return None


class PythonImportExtractor:
    """Extracts and resolves imported modules for Python files using the ast module."""

    @staticmethod
    def extract(
        file_path: Path,
        project_root: Path,
        known_files: Optional[Set[str]] = None,
        *,
        tree: Optional[ast.AST] = None,
    ) -> List[str]:
        target_ids: Set[str] = set()
        if tree is None:
            try:
                source = file_path.read_text(encoding="utf-8")
                tree = ast.parse(source, filename=str(file_path))
            except Exception:
                return []

        proj_resolved = project_root.resolve()
        my_rel = _rel_posix(file_path, project_root)
        my_dir_rel = str(PurePosixPath(my_rel).parent)
        if my_dir_rel == ".":
            my_dir_rel = ""

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    resolved = PythonImportExtractor._resolve_module(
                        alias.name, my_dir_rel, project_root, proj_resolved, known_files
                    )
                    if resolved:
                        target_ids.add(resolved)
            elif isinstance(node, ast.ImportFrom):
                level = node.level
                base_module = node.module or ""
                if level > 0:
                    parts = my_dir_rel.split("/") if my_dir_rel else []
                    up = level - 1
                    base_parts = parts[:-up] if up > 0 and up <= len(parts) else ([] if up > len(parts) else parts)
                    base_dir_rel = "/".join(base_parts)
                else:
                    base_dir_rel = my_dir_rel

                resolved = PythonImportExtractor._resolve_module(
                    base_module, base_dir_rel, project_root, proj_resolved, known_files
                )
                if resolved:
                    target_ids.add(resolved)
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    sub_mod = f"{base_module}.{alias.name}" if base_module else alias.name
                    sub_res = PythonImportExtractor._resolve_module(
                        sub_mod, base_dir_rel, project_root, proj_resolved, known_files
                    )
                    if sub_res:
                        target_ids.add(sub_res)

        target_ids.discard(f"file:{my_rel}")
        return sorted(target_ids)

    @staticmethod
    def _resolve_module(
        module_name: str,
        current_dir_rel: str,
        project_root: Path,
        proj_resolved: Path,
        known_files: Optional[Set[str]],
    ) -> Optional[str]:
        if not module_name:
            return None

        mod_path = module_name.replace(".", "/")
        prefixes = [current_dir_rel] if current_dir_rel else [""]
        for root_prefix in ("", "src", "lib"):
            if root_prefix not in prefixes:
                prefixes.append(root_prefix)

        for pref in prefixes:
            base = f"{pref}/{mod_path}" if pref else mod_path
            for suffix in (".py", "/__init__.py"):
                cand_rel = f"{base}{suffix}"
                if known_files is not None:
                    if cand_rel in known_files:
                        return f"file:{cand_rel}"
                else:
                    cand = project_root / cand_rel
                    if cand.exists() and cand.is_file():
                        try:
                            rel = cand.resolve().relative_to(proj_resolved).as_posix()
                            return f"file:{rel}"
                        except ValueError:
                            pass
        return None


class JsTsImportExtractor:
    """Extracts and resolves imports for JS, MJS, CJS, JSX, TS, and TSX files."""

    RE_STATIC = re.compile(
        r"""(?:import|export)\s+(?:(?:[\w*\s{},]*)\s+from\s+)?['"]([^'"]+)['"]""",
        re.MULTILINE,
    )
    RE_DYNAMIC = re.compile(
        r"""(?:require|import)\s*\(\s*['"]([^'"]+)['"]\s*\)""",
        re.MULTILINE,
    )

    EXTENSIONS = [
        "", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
        "/index.ts", "/index.tsx", "/index.js", "/index.jsx",
    ]

    @classmethod
    def extract(
        cls,
        file_path: Path,
        project_root: Path,
        known_files: Optional[Set[str]] = None,
        *,
        text: Optional[str] = None,
    ) -> List[str]:
        target_ids: Set[str] = set()
        if text is None:
            try:
                text = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return []

        specifiers: Set[str] = set()
        for match in cls.RE_STATIC.finditer(text):
            specifiers.add(match.group(1))
        for match in cls.RE_DYNAMIC.finditer(text):
            specifiers.add(match.group(1))

        proj_resolved = project_root.resolve()
        my_rel = _rel_posix(file_path, project_root)
        my_dir = PurePosixPath(my_rel).parent

        for spec in specifiers:
            if spec.startswith("."):
                joined = PurePosixPath(os.path.normpath((my_dir / spec).as_posix()).replace("\\", "/")).as_posix()
                if joined.startswith("../"):
                    continue
                base_rel = _strip_rel_prefix(joined)
            elif spec.startswith("/"):
                base_rel = spec.lstrip("/")
            elif spec.startswith("@/"):
                base_rel = f"src/{spec[2:]}"
            elif spec.startswith("~/"):
                base_rel = spec[2:]
            else:
                continue

            for ext in cls.EXTENSIONS:
                cand_rel = f"{base_rel}{ext}"
                if known_files is not None:
                    if cand_rel in known_files:
                        target_ids.add(f"file:{cand_rel}")
                        break
                else:
                    cand = (project_root / cand_rel).resolve()
                    if cand.exists() and cand.is_file():
                        try:
                            rel = cand.relative_to(proj_resolved).as_posix()
                            target_ids.add(f"file:{rel}")
                            break
                        except ValueError:
                            pass

        target_ids.discard(f"file:{my_rel}")
        return sorted(target_ids)


class HtmlImportExtractor:
    """Extracts imported scripts and stylesheets from HTML files."""

    RE_SCRIPT = re.compile(r"""<script\b[^>]*?\bsrc=["']([^"']+)["']""", re.IGNORECASE)
    RE_LINK = re.compile(r"""<link\b[^>]*?\bhref=["']([^"']+)["']""", re.IGNORECASE)

    @classmethod
    def extract(
        cls,
        file_path: Path,
        project_root: Path,
        known_files: Optional[Set[str]] = None,
        *,
        text: Optional[str] = None,
    ) -> List[str]:
        target_ids: Set[str] = set()
        if text is None:
            try:
                text = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return []

        specifiers: Set[str] = set()
        for m in cls.RE_SCRIPT.finditer(text):
            specifiers.add(m.group(1))
        for m in cls.RE_LINK.finditer(text):
            specifiers.add(m.group(1))

        proj_resolved = project_root.resolve()
        my_rel = _rel_posix(file_path, project_root)
        my_dir = PurePosixPath(my_rel).parent

        for spec in specifiers:
            if re.match(r"^(?:https?:|//|data:|mailto:|javascript:)", spec, re.IGNORECASE):
                continue
            clean_spec = spec.split("?")[0].split("#")[0]
            if not clean_spec:
                continue
            if clean_spec.startswith("/"):
                cand_rel = clean_spec.lstrip("/")
            else:
                cand_rel = _strip_rel_prefix(os.path.normpath((my_dir / clean_spec).as_posix()))
            if cand_rel.startswith("../"):
                continue

            resolved = _resolve_candidate_path(cand_rel, project_root, proj_resolved, known_files)
            if resolved:
                target_ids.add(resolved)

        target_ids.discard(f"file:{my_rel}")
        return sorted(target_ids)


class PhpImportExtractor:
    """Extracts include and require statements from PHP files."""

    RE_PHP = re.compile(
        r"""\b(?:include|require|include_once|require_once)\s*(?:\(\s*(?:__DIR__\s*\.\s*)?['"]([^'"]+)['"]\s*\)|(?:__DIR__\s*\.\s*)?['"]([^'"]+)['"])""",
        re.IGNORECASE,
    )

    @classmethod
    def extract(
        cls,
        file_path: Path,
        project_root: Path,
        known_files: Optional[Set[str]] = None,
        *,
        text: Optional[str] = None,
    ) -> List[str]:
        target_ids: Set[str] = set()
        if text is None:
            try:
                text = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return []

        specifiers: Set[str] = set()
        for m in cls.RE_PHP.finditer(text):
            spec = m.group(1) or m.group(2)
            if spec:
                specifiers.add(spec)

        proj_resolved = project_root.resolve()
        my_rel = _rel_posix(file_path, project_root)
        my_dir = PurePosixPath(my_rel).parent

        for spec in specifiers:
            if spec.startswith("/"):
                cand_rel = _strip_rel_prefix(os.path.normpath((my_dir / spec.lstrip("/")).as_posix()))
                alt_rel = spec.lstrip("/")
                res = (
                    _resolve_candidate_path(alt_rel, project_root, proj_resolved, known_files)
                    or _resolve_candidate_path(cand_rel, project_root, proj_resolved, known_files)
                )
            else:
                cand_rel = _strip_rel_prefix(os.path.normpath((my_dir / spec.lstrip("/")).as_posix()))
                if cand_rel.startswith("../"):
                    res = None
                else:
                    res = _resolve_candidate_path(cand_rel, project_root, proj_resolved, known_files)
            if res:
                target_ids.add(res)

        target_ids.discard(f"file:{my_rel}")
        return sorted(target_ids)


class GoImportExtractor:
    """Extracts internal package imports for Go source files."""

    RE_SINGLE = re.compile(r'^\s*import\s+(?:[A-Za-z_.\w]*\s+)?"([^"]+)"', re.MULTILINE)
    RE_BLOCK = re.compile(r'\bimport\s*\((.*?)\)', re.DOTALL)
    RE_QUOTED = re.compile(r'"([^"]+)"')
    _go_mod_cache: Dict[str, Optional[str]] = {}

    @classmethod
    def _get_go_module(cls, project_root: Path) -> Optional[str]:
        key = str(project_root)
        if key in cls._go_mod_cache:
            return cls._go_mod_cache[key]
        go_mod = project_root / "go.mod"
        mod_name: Optional[str] = None
        if go_mod.is_file():
            try:
                for line in go_mod.read_text(encoding="utf-8", errors="ignore").splitlines():
                    m = re.match(r"^\s*module\s+(\S+)", line)
                    if m:
                        mod_name = m.group(1).strip()
                        break
            except OSError:
                pass
        cls._go_mod_cache[key] = mod_name
        return mod_name

    @classmethod
    def extract(
        cls,
        file_path: Path,
        project_root: Path,
        known_files: Optional[Set[str]] = None,
        *,
        text: Optional[str] = None,
    ) -> List[str]:
        target_ids: Set[str] = set()
        if text is None:
            try:
                text = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return []

        cleaned = re.sub(r"//.*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL))
        imports: Set[str] = set()
        for m in cls.RE_SINGLE.finditer(cleaned):
            imports.add(m.group(1))
        for blk in cls.RE_BLOCK.finditer(cleaned):
            for q in cls.RE_QUOTED.finditer(blk.group(1)):
                imports.add(q.group(1))

        mod_name = cls._get_go_module(project_root)
        proj_resolved = project_root.resolve()
        my_rel = _rel_posix(file_path, project_root)

        go_files_by_dir: Optional[Dict[str, List[str]]] = None
        if known_files is not None:
            go_files_by_dir = {}
            for kf in known_files:
                if kf.endswith(".go") and not kf.endswith("_test.go"):
                    d = str(PurePosixPath(kf).parent)
                    go_files_by_dir.setdefault("" if d == "." else d, []).append(kf)

        for imp in imports:
            if "/" not in imp and not imp.startswith("."):
                continue  # Go stdlib single-segment package (fmt, os, etc.)
            rel_pkg: Optional[str] = None
            if mod_name and (imp == mod_name or imp.startswith(mod_name + "/")):
                rel_pkg = imp[len(mod_name):].lstrip("/")
            elif imp.startswith(("./", "../")):
                my_dir = PurePosixPath(my_rel).parent
                rel_pkg = _strip_rel_prefix(os.path.normpath((my_dir / imp).as_posix()))
            elif "/" in imp:
                # Try stripping host/org prefix (e.g. github.com/org/repo/pkg/auth -> pkg/auth)
                parts = imp.split("/")
                for start in range(1, len(parts)):
                    cand = "/".join(parts[start:])
                    if go_files_by_dir is not None:
                        if cand in go_files_by_dir:
                            rel_pkg = cand
                            break
                    elif (project_root / cand).is_dir():
                        rel_pkg = cand
                        break
                if rel_pkg is None and (
                    (go_files_by_dir is not None and imp in go_files_by_dir)
                    or (project_root / imp).is_dir()
                ):
                    rel_pkg = imp

            if rel_pkg is None or rel_pkg.startswith("../"):
                continue

            if go_files_by_dir is not None:
                for gf in sorted(go_files_by_dir.get(rel_pkg, []))[:5]:
                    target_ids.add(f"file:{gf}")
            else:
                pkg_dir = (project_root / rel_pkg).resolve()
                if pkg_dir.is_dir():
                    try:
                        cands = sorted(
                            p for p in pkg_dir.glob("*.go")
                            if p.is_file() and not p.name.endswith("_test.go")
                        )
                        for cand in cands[:5]:
                            rel = cand.relative_to(proj_resolved).as_posix()
                            target_ids.add(f"file:{rel}")
                    except (OSError, ValueError):
                        pass

        target_ids.discard(f"file:{my_rel}")
        return sorted(target_ids)


class RustImportExtractor:
    """Extracts `mod` and `use crate::/super::/self::` imports for Rust files."""

    RE_MOD = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_]\w*)\s*;", re.MULTILINE)
    RE_USE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?use\s+((?:crate|super|self)(?:::[A-Za-z_]\w*)+)", re.MULTILINE)

    @classmethod
    def _find_crate_src_rel(cls, my_rel: str, project_root: Path, known_files: Optional[Set[str]]) -> str:
        parts = PurePosixPath(my_rel).parts[:-1]
        # Walk up to find 'src' directory or Cargo.toml
        for idx in range(len(parts), 0, -1):
            if parts[idx - 1] == "src":
                return "/".join(parts[:idx])
            cand_toml = "/".join(parts[:idx]) + "/Cargo.toml"
            if (known_files is not None and cand_toml in known_files) or (project_root / cand_toml).is_file():
                src_sub = "/".join(parts[:idx]) + "/src"
                return src_sub
        return "src" if ((known_files is not None and any(k.startswith("src/") for k in known_files)) or (project_root / "src").is_dir()) else ""

    @classmethod
    def extract(
        cls,
        file_path: Path,
        project_root: Path,
        known_files: Optional[Set[str]] = None,
        *,
        text: Optional[str] = None,
    ) -> List[str]:
        target_ids: Set[str] = set()
        if text is None:
            try:
                text = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return []

        proj_resolved = project_root.resolve()
        my_rel = _rel_posix(file_path, project_root)
        my_dir_rel = str(PurePosixPath(my_rel).parent)
        if my_dir_rel == ".":
            my_dir_rel = ""

        # `mod foo;` declarations
        for m in cls.RE_MOD.finditer(text):
            mod_name = m.group(1)
            stem_base = my_rel[:-3] if my_rel.endswith(".rs") else my_rel
            if PurePosixPath(my_rel).name in ("lib.rs", "main.rs", "mod.rs"):
                base_dir = my_dir_rel
            else:
                base_dir = stem_base
            for suf in (f"{mod_name}.rs", f"{mod_name}/mod.rs"):
                cand_rel = f"{base_dir}/{suf}" if base_dir else suf
                res = _resolve_candidate_path(cand_rel, project_root, proj_resolved, known_files)
                if res:
                    target_ids.add(res)
                    break

        crate_src_rel = cls._find_crate_src_rel(my_rel, project_root, known_files)
        for m in cls.RE_USE.finditer(text):
            segments = m.group(1).split("::")
            head = segments[0]
            rest = segments[1:]
            if not rest:
                continue
            if head == "crate":
                base_dir = crate_src_rel
            elif head == "self":
                base_dir = my_dir_rel
            else:  # super
                parent_parts = my_dir_rel.split("/") if my_dir_rel else []
                base_dir = "/".join(parent_parts[:-1]) if parent_parts else ""

            # Try full module path down to prefix (in case last segment is a symbol)
            for end in range(len(rest), 0, -1):
                sub = "/".join(rest[:end])
                matched = False
                for suf in (f"{sub}.rs", f"{sub}/mod.rs"):
                    cand_rel = f"{base_dir}/{suf}" if base_dir else suf
                    res = _resolve_candidate_path(cand_rel, project_root, proj_resolved, known_files)
                    if res:
                        target_ids.add(res)
                        matched = True
                        break
                if matched:
                    break

        target_ids.discard(f"file:{my_rel}")
        return sorted(target_ids)


class JavaImportExtractor:
    """Extracts internal project imports for Java source files."""

    RE_IMPORT = re.compile(r"^\s*import\s+(?:static\s+)?([A-Za-z_][\w.]*)\s*;", re.MULTILINE)

    @classmethod
    def extract(
        cls,
        file_path: Path,
        project_root: Path,
        known_files: Optional[Set[str]] = None,
        *,
        text: Optional[str] = None,
    ) -> List[str]:
        target_ids: Set[str] = set()
        if text is None:
            try:
                text = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return []

        proj_resolved = project_root.resolve()
        my_rel = _rel_posix(file_path, project_root)
        java_suffix_index: Optional[Dict[str, str]] = None
        if known_files is not None:
            java_suffix_index = {kf: kf for kf in known_files if kf.endswith(".java")}

        for m in cls.RE_IMPORT.finditer(text):
            fqn = m.group(1)
            if fqn.startswith(("java.", "javax.", "sun.", "jdk.")):
                continue
            parts = fqn.split(".")
            # Handle static import like com.acme.Foo.BAR -> com/acme/Foo.java
            rel_options = ["/".join(parts) + ".java"]
            if len(parts) >= 2:
                rel_options.append("/".join(parts[:-1]) + ".java")

            matched = False
            for rel_opt in rel_options:
                for root_pref in ("src/main/java", "src/test/java", "src/java", "src", ""):
                    cand_rel = f"{root_pref}/{rel_opt}" if root_pref else rel_opt
                    res = _resolve_candidate_path(cand_rel, project_root, proj_resolved, known_files)
                    if res:
                        target_ids.add(res)
                        matched = True
                        break
                if matched:
                    break
                if java_suffix_index is not None:
                    suf = "/" + rel_opt
                    for kf in java_suffix_index:
                        if kf.endswith(suf) or kf == rel_opt:
                            target_ids.add(f"file:{kf}")
                            matched = True
                            break
                    if matched:
                        break

        target_ids.discard(f"file:{my_rel}")
        return sorted(target_ids)


class CSharpImportExtractor:
    """Extracts internal project `using` namespace references for C# files."""

    RE_USING = re.compile(r"^\s*using\s+(?:static\s+)?([A-Za-z_][\w.]*)\s*;", re.MULTILINE)

    @classmethod
    def extract(
        cls,
        file_path: Path,
        project_root: Path,
        known_files: Optional[Set[str]] = None,
        *,
        text: Optional[str] = None,
    ) -> List[str]:
        target_ids: Set[str] = set()
        if text is None:
            try:
                text = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return []

        proj_resolved = project_root.resolve()
        my_rel = _rel_posix(file_path, project_root)

        cs_by_dir: Optional[Dict[str, List[str]]] = None
        if known_files is not None:
            cs_by_dir = {}
            for kf in known_files:
                if kf.endswith(".cs"):
                    d = str(PurePosixPath(kf).parent)
                    cs_by_dir.setdefault("" if d == "." else d, []).append(kf)

        for m in cls.RE_USING.finditer(text):
            ns = m.group(1)
            if ns == "System" or ns.startswith(("System.", "Microsoft.")):
                continue
            ns_path = ns.replace(".", "/")
            parts = ns.split(".")
            candidates = [ns_path, f"src/{ns_path}"]
            if len(parts) > 1:
                sub = "/".join(parts[1:])
                candidates.extend([sub, f"src/{sub}"])

            for cand_dir in candidates:
                if cs_by_dir is not None:
                    matches = sorted(cs_by_dir.get(cand_dir, []))
                    if matches:
                        for kf in matches[:5]:
                            target_ids.add(f"file:{kf}")
                        break
                else:
                    d_path = (project_root / cand_dir).resolve()
                    if d_path.is_dir():
                        try:
                            cands = sorted(p for p in d_path.glob("*.cs") if p.is_file())
                            if cands:
                                for c in cands[:5]:
                                    target_ids.add(f"file:{c.relative_to(proj_resolved).as_posix()}")
                                break
                        except (OSError, ValueError):
                            pass

        target_ids.discard(f"file:{my_rel}")
        return sorted(target_ids)


def extract_file_imports(
    file_path: Path,
    project_root: Path,
    config: BrainConfig,
    known_files: Optional[Set[str]] = None,
    *,
    text: Optional[str] = None,
    tree: Optional[ast.AST] = None,
) -> List[str]:
    """Dispatch file to appropriate import extractor based on extension and config."""
    ext = file_path.suffix.lower().lstrip(".")
    if not ext:
        return []

    lang_key = EXT_TO_LANG_KEY.get(ext)
    if lang_key is None:
        return []

    if ext in config.languages:
        lang_enabled = config.languages[ext]
    else:
        lang_enabled = config.languages.get(lang_key, False)
    if not lang_enabled:
        return []

    if lang_key == "py":
        return PythonImportExtractor.extract(file_path, project_root, known_files=known_files, tree=tree)
    if lang_key in ("js", "jsx", "ts", "tsx"):
        return JsTsImportExtractor.extract(file_path, project_root, known_files=known_files, text=text)
    if lang_key == "html":
        return HtmlImportExtractor.extract(file_path, project_root, known_files=known_files, text=text)
    if lang_key == "php":
        return PhpImportExtractor.extract(file_path, project_root, known_files=known_files, text=text)
    if lang_key == "go":
        return GoImportExtractor.extract(file_path, project_root, known_files=known_files, text=text)
    if lang_key == "rs":
        return RustImportExtractor.extract(file_path, project_root, known_files=known_files, text=text)
    if lang_key == "java":
        return JavaImportExtractor.extract(file_path, project_root, known_files=known_files, text=text)
    if lang_key == "cs":
        return CSharpImportExtractor.extract(file_path, project_root, known_files=known_files, text=text)
    return []


# ============================================================================
# CODE SYMBOL EXTRACTION
# ============================================================================

_CONTROL_KEYWORDS = {
    "if", "else", "for", "while", "switch", "case", "catch", "try", "finally",
    "return", "throw", "new", "await", "typeof", "void", "delete", "yield",
    "using", "lock", "foreach", "synchronized", "super", "this", "constructor",
}

_RE_JS_DECL = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?"
    r"(?:function\*?|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)",
    re.MULTILINE,
)
_RE_JS_CONST_FN = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*"
    r"(?:async\s+)?(?:function|\(|[A-Za-z_$][\w$]*\s*=>|new\s+)",
    re.MULTILINE,
)
_RE_JS_EXPORT_CONST = re.compile(
    r"^\s*export\s+(?:const|let|var)\s+([A-Za-z_$][\w$]*)\b",
    re.MULTILINE,
)
_RE_JS_METHOD = re.compile(
    r"^\s{1,6}(?:public|private|protected|async|static|readonly|\s)*"
    r"([a-zA-Z_$][\w$]*)\s*(?:<[^>]+>)?\s*\([^;{]*\)\s*(?::\s*[^{;\n]+)?\{",
    re.MULTILINE,
)
_RE_ROUTE = re.compile(r"""\.\s*(?:get|post|put|delete|patch|use)\s*\(\s*['"](/[^'"]*)['"]""")

_RE_GO_FUNC = re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*[\[(]", re.MULTILINE)
_RE_GO_TYPE = re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+(?:struct|interface)\b", re.MULTILINE)

_RE_RS_SYM = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?"
    r"(?:fn|struct|enum|trait|type|mod)\s+([A-Za-z_]\w*)",
    re.MULTILINE,
)

_RE_JAVA_CS_TYPE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|static|final|abstract|sealed|partial|readonly)\s+)*"
    r"(?:class|interface|struct|enum|record)\s+([A-Za-z_]\w*)",
    re.MULTILINE,
)
_RE_JAVA_CS_METHOD = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|static|final|abstract|virtual|override|async|synchronized)\s+)+"
    r"(?:[\w<>\[\],.?]+\s+)+([A-Za-z_]\w*)\s*\(",
    re.MULTILINE,
)

_RE_PHP_SYM = re.compile(
    r"^\s*(?:abstract\s+|final\s+)?(?:class|interface|trait|function)\s+([A-Za-z_]\w*)",
    re.MULTILINE | re.IGNORECASE,
)

_RE_MD_HEADING = re.compile(r"^#{1,3}\s+(.+)$", re.MULTILINE)
_RE_HTML_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_RE_HTML_H = re.compile(r"<h[12][^>]*>(.*?)</h[12]>", re.IGNORECASE | re.DOTALL)


def _append_unique_symbol(out: List[str], seen: Set[str], sym: str, max_symbols: int) -> None:
    s = sym.strip()
    if len(s) < 2 or s in seen or s.lower() in _CONTROL_KEYWORDS or len(out) >= max_symbols:
        return
    seen.add(s)
    out.append(s[:80])


def extract_file_symbols(
    file_path: Path,
    *,
    text: Optional[str] = None,
    tree: Optional[ast.AST] = None,
    max_symbols: int = MAX_SYMBOLS_PER_NODE,
) -> List[str]:
    """Extract up to `max_symbols` meaningful symbols/headings/routes from a file."""
    ext = file_path.suffix.lower().lstrip(".")
    name_low = file_path.name.lower()
    if text is None and tree is None:
        try:
            text = file_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return []

    symbols: List[str] = []
    seen: Set[str] = set()

    if ext == "py":
        if tree is None and text is not None:
            try:
                tree = ast.parse(text, filename=str(file_path))
            except Exception:
                tree = None
        if tree is not None and isinstance(tree, ast.Module):
            for stmt in tree.body:
                if isinstance(stmt, ast.ClassDef):
                    _append_unique_symbol(symbols, seen, stmt.name, max_symbols)
                    for sub in stmt.body:
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            if not sub.name.startswith("__"):
                                _append_unique_symbol(symbols, seen, sub.name, max_symbols)
                elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    _append_unique_symbol(symbols, seen, stmt.name, max_symbols)
                    for dec in stmt.decorator_list:
                        if isinstance(dec, ast.Call) and dec.args:
                            arg0 = dec.args[0]
                            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str) and arg0.value.startswith("/"):
                                _append_unique_symbol(symbols, seen, arg0.value, max_symbols)
                elif isinstance(stmt, ast.Assign):
                    for tgt in stmt.targets:
                        if isinstance(tgt, ast.Name) and tgt.id.isupper() and len(tgt.id) >= 3:
                            _append_unique_symbol(symbols, seen, tgt.id, max_symbols)
        return symbols

    if text is None:
        return symbols

    if ext in ("js", "mjs", "cjs", "jsx", "ts", "tsx"):
        for rx in (_RE_JS_DECL, _RE_JS_CONST_FN, _RE_JS_EXPORT_CONST, _RE_JS_METHOD):
            for m in rx.finditer(text):
                _append_unique_symbol(symbols, seen, m.group(1), max_symbols)
        for m in _RE_ROUTE.finditer(text):
            _append_unique_symbol(symbols, seen, m.group(1), max_symbols)
        return symbols

    if ext == "go":
        for rx in (_RE_GO_TYPE, _RE_GO_FUNC):
            for m in rx.finditer(text):
                _append_unique_symbol(symbols, seen, m.group(1), max_symbols)
        return symbols

    if ext == "rs":
        for m in _RE_RS_SYM.finditer(text):
            _append_unique_symbol(symbols, seen, m.group(1), max_symbols)
        return symbols

    if ext in ("java", "cs"):
        for rx in (_RE_JAVA_CS_TYPE, _RE_JAVA_CS_METHOD):
            for m in rx.finditer(text):
                _append_unique_symbol(symbols, seen, m.group(1), max_symbols)
        return symbols

    if ext == "php":
        for m in _RE_PHP_SYM.finditer(text):
            _append_unique_symbol(symbols, seen, m.group(1), max_symbols)
        return symbols

    if ext in ("html", "htm"):
        for rx in (_RE_HTML_TITLE, _RE_HTML_H):
            for m in rx.finditer(text):
                clean = re.sub(r"<[^>]+>", "", m.group(1))
                clean = " ".join(clean.split())
                if clean:
                    _append_unique_symbol(symbols, seen, clean, max_symbols)
        return symbols

    if ext in ("md", "mdx"):
        stripped = re.sub(r"<!--\s*BRAIN:START.*?<!--\s*BRAIN:END\s*-->", "", text, flags=re.DOTALL | re.IGNORECASE)
        for m in _RE_MD_HEADING.finditer(stripped):
            hd = re.sub(r"<[^>]+>", "", m.group(1)).strip()
            if hd and not hd.startswith(("![", "[![")):
                _append_unique_symbol(symbols, seen, hd, max_symbols)
        return symbols

    if name_low == "package.json":
        try:
            pkg = json.loads(text)
            if isinstance(pkg, dict):
                if pkg.get("name"):
                    _append_unique_symbol(symbols, seen, str(pkg["name"]), max_symbols)
                scripts = pkg.get("scripts")
                if isinstance(scripts, dict):
                    for sk in list(scripts.keys())[:10]:
                        _append_unique_symbol(symbols, seen, str(sk), max_symbols)
        except Exception:
            pass
    elif name_low in ("pyproject.toml", "cargo.toml"):
        m = re.search(r'^\s*name\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
        if m:
            _append_unique_symbol(symbols, seen, m.group(1), max_symbols)
    elif name_low == "go.mod":
        m = re.search(r"^\s*module\s+(\S+)", text, re.MULTILINE)
        if m:
            _append_unique_symbol(symbols, seen, m.group(1), max_symbols)

    return symbols


# ============================================================================
# CLEAN AUTO-SUMMARIES & PROJECT DESCRIPTION
# ============================================================================

_BOILERPLATE_LINE_RE = re.compile(
    r"^(?:#!.*|-\*-.*-\*-|coding[:=].*|<!doctype\b.*|<\?php.*|\?>|"
    r"from\s+__future__\s+import\b.*|import\s+.*|from\s+\S+\s+import\b.*|"
    r"export\s+\{.*|require\(|module\.exports\b.*|use\s+strict\b.*|"
    r"@[A-Za-z_]\w*(?:\(.*\))?|\{|\}|\[|\]|/\*\*?|\*/|---|===|```.*)$",
    re.IGNORECASE,
)

_LANG_DISPLAY_NAMES: Dict[str, str] = {
    "py": "Python",
    "js": "JavaScript",
    "mjs": "JavaScript module",
    "cjs": "CommonJS module",
    "jsx": "React JSX",
    "ts": "TypeScript",
    "tsx": "React TSX",
    "html": "HTML",
    "htm": "HTML",
    "php": "PHP",
    "go": "Go",
    "rs": "Rust",
    "java": "Java",
    "cs": "C#",
    "css": "CSS stylesheet",
    "scss": "SCSS stylesheet",
    "md": "Markdown document",
    "mdx": "MDX document",
    "json": "JSON configuration",
    "toml": "TOML configuration",
    "yaml": "YAML configuration",
    "yml": "YAML configuration",
    "sql": "SQL script",
    "sh": "Shell script",
}


def _is_clean_prose_summary(s: str) -> bool:
    """Return True if candidate summary string is genuine human-readable prose."""
    text = " ".join(s.split()).strip()
    if len(text) < 6:
        return False
    low = text.lower()
    if low.startswith(("<!doctype", "<?php", "<", "from __future__", "![", "[![", "eslint-", "@ts-")):
        return False
    if "-*- coding:" in low:
        return False
    if re.search(r"<(?:img|p|div|html|meta|head|body|script|link)\b", low):
        return False
    if text in ("{", "}", "[", "]", "/**", "*/", "---", "==="):
        return False
    if re.match(
        r"^(?:import |from |export |require\(|module\.exports|@dataclass\b|"
        r"class\s+\w+|def\s+\w+|async\s+def\s+\w+|function\s+\w+|"
        r"const\s+\w+|let\s+\w+|var\s+\w+|interface\s+\w+|type\s+\w+|Any,?$)",
        text,
    ):
        return False
    if len(re.findall(r"[A-Za-z]{2,}", text)) < 2:
        return False
    return True


def _extract_leading_comment_prose(text: str, ext: str) -> str:
    """Extract clean prose from top-of-file JSDoc, block, HTML, or line comments."""
    lines = text.splitlines()
    if ext in ("md", "mdx"):
        stripped = re.sub(r"<!--\s*BRAIN:START.*?<!--\s*BRAIN:END\s*-->", "", text, flags=re.DOTALL | re.IGNORECASE)
        heading = ""
        for raw in stripped.splitlines():
            s = raw.strip()
            if not s or s.startswith(("<", "![", "[![", "```", "---", "===")):
                continue
            if re.match(r"^#{1,6}\s+", s):
                cand_h = re.sub(r"^#{1,6}\s+", "", s)
                cand_h = re.sub(r"<[^>]+>", "", cand_h).strip()
                if not heading and _is_clean_prose_summary(cand_h):
                    heading = cand_h
                continue
            plain = re.sub(r"<[^>]+>", "", s).strip()
            if _is_clean_prose_summary(plain):
                if heading and heading.lower() not in plain.lower():
                    return f"{heading}: {plain}"[:MAX_SUMMARY_LENGTH]
                return plain[:MAX_SUMMARY_LENGTH]
        return heading[:MAX_SUMMARY_LENGTH]

    if ext in ("html", "htm"):
        for raw in lines[:12]:
            s = raw.strip()
            if s.startswith("<!--"):
                inner = re.sub(r"^<!--\s*|\s*-->$", "", s).strip()
                if _is_clean_prose_summary(inner):
                    return inner[:MAX_SUMMARY_LENGTH]
        title_m = _RE_HTML_TITLE.search(text)
        h1_m = _RE_HTML_H.search(text)
        parts: List[str] = []
        if title_m:
            t_clean = " ".join(re.sub(r"<[^>]+>", "", title_m.group(1)).split())
            if t_clean:
                parts.append(t_clean)
        if h1_m:
            h_clean = " ".join(re.sub(r"<[^>]+>", "", h1_m.group(1)).split())
            if h_clean and h_clean not in parts:
                parts.append(h_clean)
        if parts:
            return f"HTML template for {' - '.join(parts)}"[:MAX_SUMMARY_LENGTH]
        return ""

    # Block doc comments (/** ... */ or /* ... */) near top of file
    head_slice = "\n".join(lines[:30])
    block_m = re.match(r"^\s*(?:<\?php\s*)?/\*\*?(.*?)\*/", head_slice, re.DOTALL)
    if block_m:
        cleaned_lines = []
        for ln in block_m.group(1).splitlines():
            ln_c = re.sub(r"^\s*\*+\s?", "", ln).strip()
            if ln_c and not ln_c.startswith("@"):
                cleaned_lines.append(ln_c)
        cand = " ".join(cleaned_lines).strip()
        if _is_clean_prose_summary(cand):
            return cand[:MAX_SUMMARY_LENGTH]

    # Leading single-line comments (//, //!, ///, #) skipping shebangs/coding cookies
    comment_parts: List[str] = []
    for raw in lines[:20]:
        s = raw.strip()
        if not s:
            if comment_parts:
                break
            continue
        if s in ("<?php", "?>") or s.startswith(("#!", "-*-")) or "coding:" in s or "coding=" in s:
            continue
        if s.startswith(("//!", "///", "//", "#")):
            c = re.sub(r"^(?://!|///|//+|#+)\s*", "", s).strip()
            if c and not _BOILERPLATE_LINE_RE.match(c):
                comment_parts.append(c)
                if len(" ".join(comment_parts)) >= 140:
                    break
        else:
            break

    cand = " ".join(comment_parts).strip()
    if _is_clean_prose_summary(cand):
        return cand[:MAX_SUMMARY_LENGTH]
    return ""


def _synthesize_structural_summary(
    file_path: Path,
    *,
    symbols: Optional[List[str]] = None,
    imports: Optional[List[str]] = None,
    text: Optional[str] = None,
) -> str:
    """Build clean structural summary when no prose docstring/comment exists."""
    ext = file_path.suffix.lower().lstrip(".")
    name = file_path.name
    low_name = name.lower()

    if low_name in INSTRUCTION_DOC_PATHS or name in ("AGENTS.md", "GEMINI.md", "copilot-instructions.md"):
        return "Agent instruction rules configured with Project Brain workflow."

    if low_name == "package.json" and text:
        try:
            pkg = json.loads(text)
            if isinstance(pkg, dict):
                desc = str(pkg.get("description") or "").strip()
                if _is_clean_prose_summary(desc):
                    return desc[:MAX_SUMMARY_LENGTH]
                pname = pkg.get("name") or file_path.parent.name
                ver = pkg.get("version") or ""
                ver_s = f" v{ver}" if ver else ""
                return f"Node package manifest for {pname}{ver_s}."[:MAX_SUMMARY_LENGTH]
        except Exception:
            pass

    if ext == "json" and text:
        try:
            obj = json.loads(text)
            if isinstance(obj, dict) and obj:
                keys = ", ".join(str(k) for k in list(obj.keys())[:5])
                return f"JSON configuration for {file_path.stem} defining {keys}."[:MAX_SUMMARY_LENGTH]
        except Exception:
            pass

    if name == "__init__.py":
        pkg_name = file_path.parent.name or "package"
        if symbols:
            return f"Python package initializer for {pkg_name} exporting {', '.join(symbols[:4])}."[:MAX_SUMMARY_LENGTH]
        return f"Python package initializer for {pkg_name}."[:MAX_SUMMARY_LENGTH]

    lang = _LANG_DISPLAY_NAMES.get(ext, f"{ext.upper()} source" if ext else "Project")
    sym_list = list(symbols or [])
    imp_list = [i[5:] if i.startswith("file:") else i for i in (imports or [])]

    parts: List[str] = [f"{lang} module {file_path.stem}"]
    if sym_list:
        parts.append(f"defining {', '.join(sym_list[:4])}")
    if imp_list:
        imp_names = [PurePosixPath(p).name for p in imp_list[:3]]
        parts.append(f"importing {', '.join(imp_names)}")
    summary = " ".join(parts).strip() + "."
    return summary[:MAX_SUMMARY_LENGTH]


def _extract_file_summary_with_quality(
    file_path: Path,
    *,
    symbols: Optional[List[str]] = None,
    imports: Optional[List[str]] = None,
    text: Optional[str] = None,
    tree: Optional[ast.AST] = None,
) -> Tuple[str, bool]:
    """
    Return (summary_text, had_prose_docstring).
    had_prose_docstring=True when extracted from genuine docstring/comment/heading;
    False when synthesized from structural metadata.
    """
    if text is None and tree is None:
        try:
            text = file_path.read_text(encoding="utf-8", errors="ignore")
        except OSError as err:
            raise BrainStorageError(f"Could not read source file {file_path}: {err}") from err

    ext = file_path.suffix.lower().lstrip(".")
    if ext == "py":
        if tree is None and text is not None:
            try:
                tree = ast.parse(text, filename=str(file_path))
            except (SyntaxError, ValueError):
                tree = None
        if tree is not None:
            docstring = ast.get_docstring(tree, clean=True)
            if docstring:
                clean_doc = " ".join(docstring.split())
                if _is_clean_prose_summary(clean_doc):
                    return clean_doc[:MAX_SUMMARY_LENGTH], True

    if text is not None:
        prose = _extract_leading_comment_prose(text, ext)
        if prose:
            return prose, True

    if symbols is None:
        symbols = extract_file_symbols(file_path, text=text, tree=tree)
    synth = _synthesize_structural_summary(file_path, symbols=symbols, imports=imports, text=text)
    return synth, False


def generate_file_summary(
    file_path: Path,
    *,
    symbols: Optional[List[str]] = None,
    imports: Optional[List[str]] = None,
    text: Optional[str] = None,
    tree: Optional[ast.AST] = None,
) -> str:
    """Generate a clean prose or structural summary for a source/doc file."""
    summary, _ = _extract_file_summary_with_quality(
        file_path, symbols=symbols, imports=imports, text=text, tree=tree
    )
    return summary


def infer_project_description(project_root: Path) -> str:
    """Infer a clean project description from README, pyproject.toml, or package.json."""
    for name in ("README.md", "readme.md", "README"):
        p = project_root / name
        if p.is_file():
            try:
                raw = p.read_text(encoding="utf-8", errors="ignore")
                # Strip HTML comments and HTML tags cleanly
                raw = re.sub(r"<!--.*?-->", "", raw, flags=re.DOTALL)
                in_code = False
                for line in raw.splitlines():
                    s = line.strip()
                    if s.startswith("```"):
                        in_code = not in_code
                        continue
                    if in_code or not s:
                        continue
                    if s.startswith(("#", "!", "[![", "---", "===", "|")):
                        continue
                    # Strip inline HTML tags like <p ...>, <img ...>, </p>
                    plain = re.sub(r"<[^>]+>", " ", s).strip()
                    plain = " ".join(plain.split())
                    if len(plain) > 20 and _is_clean_prose_summary(plain):
                        return plain[:200]
            except OSError:
                pass

    pkg_path = project_root / "package.json"
    if pkg_path.is_file():
        try:
            pkg = json.loads(pkg_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(pkg, dict):
                desc = str(pkg.get("description") or "").strip()
                if _is_clean_prose_summary(desc):
                    return desc[:200]
                if pkg.get("name"):
                    return f"{pkg['name']} project repository."[:200]
        except Exception:
            pass

    pyp_path = project_root / "pyproject.toml"
    if pyp_path.is_file():
        try:
            raw = pyp_path.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r'^\s*description\s*=\s*["\']([^"\']+)["\']', raw, re.MULTILINE)
            if m and _is_clean_prose_summary(m.group(1)):
                return m.group(1)[:200]
        except OSError:
            pass

    return "Persistent knowledge graph memory for AI coding agents."


# ============================================================================
# HYBRID GRAPH-BM25 QUERY ENGINE
# ============================================================================

class GraphQueryEngine:
    """
    Executes anti-rambling query-driven BM25 + exact-ID fast path + degree-damped
    graph search over project-brain knowledge nodes.
    """

    def __init__(
        self,
        nodes: Dict[str, Node],
        edges: List[Edge],
        cache: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.nodes = nodes
        self.edges = edges
        self.last_depth = 0
        self.last_budget_chars = 0
        self.last_superseded_filtered = sum(1 for n in nodes.values() if n.status == "superseded")
        self.last_edges_omitted: Dict[str, int] = {}
        self.last_match_reasons: Dict[str, List[str]] = {}

        active_ids: Set[str] = {nid for nid, n in nodes.items() if n.status != "superseded"}
        self._active_ids: Set[str] = active_ids
        self._id_lower_map: Dict[str, str] = {nid.lower(): nid for nid in active_ids}
        self._field_cache: Dict[str, Tuple[Dict[str, Dict[str, int]], Set[str], int]] = {}
        self.adj: Dict[str, List[Tuple[str, float]]] = {nid: [] for nid in active_ids}
        self.incident_edges: Dict[str, List[Edge]] = {nid: [] for nid in active_ids}
        self.degrees: Dict[str, int] = {nid: 0 for nid in active_ids}

        for e in edges:
            if e.deleted:
                continue
            if e.src in active_ids and e.dst in active_ids:
                ew = EDGE_TYPE_WEIGHTS.get(e.type, 0.65) * max(0.05, float(e.weight))
                self.adj[e.src].append((e.dst, ew))
                self.adj[e.dst].append((e.src, ew))
                self.incident_edges[e.src].append(e)
                self.incident_edges[e.dst].append(e)
                self.degrees[e.src] += 1
                self.degrees[e.dst] += 1

    def _tokenize_node_fields(self, nid: str) -> Tuple[Dict[str, Dict[str, int]], Set[str], int]:
        """Lazily tokenize a node's fields and cache for subsequent queries on this engine."""
        cached = self._field_cache.get(nid)
        if cached is not None:
            return cached

        n = self.nodes[nid]
        sym_counts: Dict[str, int] = {}
        tp_counts: Dict[str, int] = {}
        tag_set: Set[str] = set()
        sum_counts: Dict[str, int] = {}
        exact_syms: Set[str] = set()

        for sym in n.symbols:
            exact_syms.add(sym.lower())
            for t in tokenize_identifier_aware(sym):
                sym_counts[t] = sym_counts.get(t, 0) + 1
                nt = _normalize_plural(t)
                if nt != t:
                    sym_counts[nt] = sym_counts.get(nt, 0) + 1

        for field_text in (n.title, n.path or ""):
            for t in tokenize_identifier_aware(field_text):
                tp_counts[t] = tp_counts.get(t, 0) + 1
                nt = _normalize_plural(t)
                if nt != t:
                    tp_counts[nt] = tp_counts.get(nt, 0) + 1

        for tag in n.tags:
            for t in tokenize_identifier_aware(tag):
                tag_set.add(t)
                tag_set.add(_normalize_plural(t))
        tag_counts = {t: 1 for t in tag_set}

        for t in tokenize_identifier_aware(n.summary):
            sum_counts[t] = sum_counts.get(t, 0) + 1
            nt = _normalize_plural(t)
            if nt != t:
                sum_counts[nt] = sum_counts.get(nt, 0) + 1

        fields = {
            "sym": sym_counts,
            "tp": tp_counts,
            "tags": tag_counts,
            "sum": sum_counts,
        }
        dl = max(
            1,
            sum(sym_counts.values()) + sum(tp_counts.values()) + len(tag_counts) + sum(sum_counts.values()),
        )
        entry = (fields, exact_syms, dl)
        self._field_cache[nid] = entry
        return entry

    def _score_candidates(
        self,
        candidate_data: List[Tuple[str, Dict[str, Dict[str, int]], Set[str], int]],
        *,
        raw_lower: str,
        raw_words: List[str],
        content_tokens: List[str],
        tok_weights: Dict[str, float],
        compound_match_tokens: List[str],
        compound_tokens: Set[str],
        raw_sub_tokens: List[str],
        df_map: Dict[str, int],
        n_docs: int,
        avgdl: float,
    ) -> Tuple[Dict[str, float], Dict[str, List[str]]]:
        """Compute base exact/BM25/phrase/tie-break scores and match reasons for candidates."""
        base_scores: Dict[str, float] = {}
        reasons_map: Dict[str, List[str]] = {}
        k1 = 1.2
        b = 0.5
        n_docs = max(1, n_docs)
        avgdl = max(1.0, avgdl)

        for nid, fields, exact_syms, dl in candidate_data:
            node = self.nodes[nid]
            score = 0.0
            reasons: List[str] = []

            if nid.lower() == raw_lower:
                score += 100.0
                reasons.append("exact_id")
            elif node.path and node.path.lower() == raw_lower:
                score += 100.0
                reasons.append("exact_path")

            if raw_lower in exact_syms or any(ct in exact_syms for ct in compound_tokens):
                score += 35.0
                reasons.append("exact_sym")

            for comp in compound_match_tokens:
                if fields["sym"].get(comp, 0) or fields["tp"].get(comp, 0) or fields["sum"].get(comp, 0):
                    score += 18.0
                    if "sym" not in reasons and fields["sym"].get(comp, 0):
                        reasons.append("sym")
                    elif "title/path" not in reasons and fields["tp"].get(comp, 0):
                        reasons.append("title/path")

            matched_tokens = 0
            tp_matched = 0
            saw_sym = False
            saw_tp = False
            saw_tag = False
            saw_sum = False

            for tok in content_tokens:
                c_sym = fields["sym"].get(tok, 0)
                c_tp = fields["tp"].get(tok, 0)
                c_tag = fields["tags"].get(tok, 0)
                c_sum = fields["sum"].get(tok, 0)

                if c_sym or c_tp or c_tag or c_sum:
                    matched_tokens += 1
                    if c_sym:
                        saw_sym = True
                    if c_tp:
                        tp_matched += 1
                        saw_tp = True
                    if c_tag:
                        saw_tag = True
                    if c_sum:
                        saw_sum = True

                    tw = tok_weights.get(tok, 1.0)
                    df = df_map.get(tok, 1)
                    idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
                    tf_w = (5.0 * min(3, c_sym)) + (3.5 * min(3, c_tp)) + (3.0 * min(1, c_tag)) + (2.0 * min(3, c_sum))
                    bm25 = idf * (tf_w * (k1 + 1.0)) / (tf_w + k1 * (1.0 - b + b * (dl / avgdl)))
                    field_floor = (2.5 if c_sym else 0.0) + (2.0 if c_tp else 0.0) + (1.5 if c_tag else 0.0) + (1.0 if c_sum else 0.0)
                    score += ((bm25 * 4.0) + field_floor) * tw

            if saw_sym and "sym" not in reasons and "exact_sym" not in reasons:
                reasons.append("sym")
            if saw_tp and "title/path" not in reasons and "exact_path" not in reasons:
                reasons.append("title/path")
            if saw_tag and "tag" not in reasons:
                reasons.append("tag")
            if saw_sum and "summary" not in reasons:
                reasons.append("summary")

            if node.type in content_tokens:
                if matched_tokens > 0 or len(content_tokens) == 1:
                    matched_tokens += 1
                    score += 12.0
                    if "type" not in reasons:
                        reasons.append("type")

            if len(content_tokens) > 1 and matched_tokens > 0:
                cov = matched_tokens / float(len(content_tokens))
                score += (cov ** 2) * 10.0
                if tp_matched == len(content_tokens):
                    score += 8.0

            if len(raw_words) > 1:
                title_low = node.title.lower()
                path_low = (node.path or "").lower()
                sum_low = node.summary.lower()
                phrase_pat = " ".join(raw_sub_tokens)
                if raw_lower in title_low:
                    score += 10.0
                    if "phrase" not in reasons:
                        reasons.append("phrase")
                elif phrase_pat and phrase_pat in path_low.replace("/", " ").replace("_", " "):
                    score += 8.0
                    if "phrase" not in reasons:
                        reasons.append("phrase")
                if raw_lower in sum_low:
                    score += 6.0
                    if "phrase" not in reasons:
                        reasons.append("phrase")

            if score > 0.0:
                # Gentle structural tie-breaker favoring rich modules over bare leaf filler files
                if node.symbols:
                    score += 0.12
                if self.degrees.get(nid, 0) > 0:
                    score += 0.12
                if node.status == "done":
                    score *= 0.85
                base_scores[nid] = score
                reasons_map[nid] = reasons[:3]

        return base_scores, reasons_map

    @staticmethod
    def _prioritize_edges(node_id: str, edges: List[Edge]) -> List[Edge]:
        """Sort edges putting semantic non-imports edges first, then imports by weight."""
        def _sort_key(e: Edge) -> Tuple[int, float, str, str, str]:
            is_imp = 1 if e.type == "imports" else 0
            pri = -EDGE_TYPE_WEIGHTS.get(e.type, 0.5)
            return (is_imp, pri, -e.weight, e.src if e.src != node_id else e.dst, e.type)
        return sorted(edges, key=_sort_key)

    def query(
        self,
        keyword_or_id: str,
        max_depth: Optional[int] = 2,
        filter_type: Optional[str] = None,
        top_k: int = 20,
        token_budget: Optional[int] = None,
    ) -> List[Tuple[Node, float, List[Edge]]]:
        """
        Score nodes by exact-ID fast path or query-driven BM25 over matching
        candidates, plus degree-damped BFS graph proximity boost.
        """
        raw_query = keyword_or_id.strip()
        if not raw_query:
            self.last_match_reasons = {}
            return []

        raw_lower = raw_query.lower()
        raw_words = [w.strip() for w in raw_query.split() if w.strip()]

        all_tokens: List[str] = []
        seen_tok: Set[str] = set()
        tok_weights: Dict[str, float] = {}
        compound_match_tokens: List[str] = []
        for w in raw_words:
            subs = tokenize_identifier_aware(w, include_compound=False)
            if len(subs) > 1:
                sub_w = 1.0 / math.sqrt(len(subs))
                comp = "".join(s.lower() for s in subs)
                if comp and comp not in compound_match_tokens:
                    compound_match_tokens.append(comp)
            else:
                sub_w = 1.0
            for t in subs:
                nt = _normalize_plural(t)
                tok_weights[nt] = max(tok_weights.get(nt, 0.0), sub_w)
                if nt not in seen_tok:
                    seen_tok.add(nt)
                    all_tokens.append(nt)
        if not all_tokens:
            all_tokens = [w.lower() for w in raw_words]
            for t in all_tokens:
                tok_weights[t] = 1.0

        content_tokens = [t for t in all_tokens if t not in QUERY_STOPWORDS]
        if not content_tokens:
            content_tokens = list(all_tokens)

        compound_tokens = {w.lower() for w in raw_words if w}
        raw_sub_tokens = [
            _normalize_plural(t)
            for w in raw_words
            for t in tokenize_identifier_aware(w, include_compound=False)
            if t.lower() not in QUERY_STOPWORDS
        ] or list(content_tokens)

        exact_seed_id = self._id_lower_map.get(raw_lower)
        is_exact_id_fast = (
            exact_seed_id is not None
            and not filter_type
            and (max_depth is None or max_depth < 1)
        )

        df_map: Dict[str, int] = {tok: 0 for tok in content_tokens}
        candidate_data: List[Tuple[str, Dict[str, Dict[str, int]], Set[str], int]] = []

        if is_exact_id_fast and exact_seed_id is not None:
            # Exact-ID fast path: tokenize & score only exact seed + 1-hop neighbors
            fast_ids = [exact_seed_id] + sorted({nb for nb, _ in self.adj.get(exact_seed_id, [])})
            total_dl = 0
            for nid in fast_ids:
                fields, exact_syms, dl = self._tokenize_node_fields(nid)
                total_dl += dl
                candidate_data.append((nid, fields, exact_syms, dl))
                for tok in content_tokens:
                    if fields["sym"].get(tok, 0) or fields["tp"].get(tok, 0) or fields["tags"].get(tok, 0) or fields["sum"].get(tok, 0):
                        df_map[tok] = df_map.get(tok, 0) + 1
            n_docs = max(1, len(fast_ids))
            avgdl = total_dl / float(n_docs)
            base_scores, reasons_map = self._score_candidates(
                candidate_data,
                raw_lower=raw_lower,
                raw_words=raw_words,
                content_tokens=content_tokens,
                tok_weights=tok_weights,
                compound_match_tokens=compound_match_tokens,
                compound_tokens=compound_tokens,
                raw_sub_tokens=raw_sub_tokens,
                df_map=df_map,
                n_docs=n_docs,
                avgdl=avgdl,
            )
            effective_depth = 1
            seed_items = [(exact_seed_id, base_scores.get(exact_seed_id, 100.0))]
        else:
            # Query-term-only BM25: fast substring pre-filter avoids tokenizing unrelated nodes
            filter_needles = set(content_tokens) | set(compound_match_tokens)
            single_type_kw = content_tokens[0] if len(content_tokens) == 1 else None
            matched_ids: List[str] = []
            total_char_tokens = 0.0
            n_active = len(self._active_ids)

            for nid in self._active_ids:
                n = self.nodes[nid]
                parts = [n.title, n.path or "", n.summary]
                if n.symbols:
                    parts.append(" ".join(n.symbols))
                if n.tags:
                    parts.append(" ".join(n.tags))
                blob_low = " ".join(parts).lower()
                total_char_tokens += max(1.0, len(blob_low) * 0.22)
                if (
                    nid == exact_seed_id
                    or (n.path and n.path.lower() == raw_lower)
                    or (single_type_kw and n.type == single_type_kw)
                    or any(needle in blob_low for needle in filter_needles)
                ):
                    matched_ids.append(nid)

            n_docs = max(1, n_active)
            avgdl = (total_char_tokens / float(n_active)) if n_active > 0 else 1.0

            for nid in matched_ids:
                fields, exact_syms, dl = self._tokenize_node_fields(nid)
                candidate_data.append((nid, fields, exact_syms, dl))
                for tok in content_tokens:
                    if fields["sym"].get(tok, 0) or fields["tp"].get(tok, 0) or fields["tags"].get(tok, 0) or fields["sum"].get(tok, 0):
                        df_map[tok] = df_map.get(tok, 0) + 1

            base_scores, reasons_map = self._score_candidates(
                candidate_data,
                raw_lower=raw_lower,
                raw_words=raw_words,
                content_tokens=content_tokens,
                tok_weights=tok_weights,
                compound_match_tokens=compound_match_tokens,
                compound_tokens=compound_tokens,
                raw_sub_tokens=raw_sub_tokens,
                df_map=df_map,
                n_docs=n_docs,
                avgdl=avgdl,
            )

            if max_depth is None or max_depth < 1:
                exact_match = any(
                    nid.lower() == raw_lower or (self.nodes[nid].path and self.nodes[nid].path.lower() == raw_lower)
                    for nid in base_scores
                )
                strong_match_count = sum(s >= 10.0 for s in base_scores.values())
                if exact_match:
                    effective_depth = 1
                elif strong_match_count <= 3:
                    effective_depth = 2
                else:
                    effective_depth = 1
            else:
                effective_depth = max_depth

            seed_items = sorted(base_scores.items(), key=lambda x: (-x[1], x[0]))[:80]

        self.last_depth = effective_depth

        # Degree-damped BFS proximity boost
        neighbor_boosts: Dict[str, List[float]] = {}
        for seed_id, seed_score in seed_items:
            best_depth_seen: Dict[str, int] = {seed_id: 0}
            q: deque[Tuple[str, int, float]] = deque([(seed_id, 0, 1.0)])
            per_seed_best: Dict[str, float] = {}

            while q:
                curr_id, depth, path_weight = q.popleft()
                if depth >= effective_depth:
                    continue
                next_depth = depth + 1
                decay = 0.5 ** next_depth

                for neighbor, edge_w in self.adj.get(curr_id, []):
                    if neighbor == seed_id:
                        continue
                    deg = max(1, self.degrees.get(neighbor, 1))
                    cum_w = path_weight * edge_w
                    boost = seed_score * cum_w * decay / math.sqrt(deg)
                    if boost > per_seed_best.get(neighbor, 0.0):
                        per_seed_best[neighbor] = boost
                    prev_d = best_depth_seen.get(neighbor)
                    if prev_d is None or next_depth < prev_d:
                        best_depth_seen[neighbor] = next_depth
                        q.append((neighbor, next_depth, cum_w))

            for neighbor, boost in per_seed_best.items():
                neighbor_boosts.setdefault(neighbor, []).append(boost)

        total_scores: Dict[str, float] = dict(base_scores)
        for nid, boosts in neighbor_boosts.items():
            boosts.sort(reverse=True)
            agg = boosts[0] + 0.25 * sum(boosts[1:6])
            node = self.nodes.get(nid)
            if node and node.type in ("decision", "bug") and node.status == "active":
                agg *= 1.15
            total_scores[nid] = total_scores.get(nid, 0.0) + agg
            cur_r = reasons_map.setdefault(nid, [])
            if "neighbor" not in cur_r and len(cur_r) < 3:
                cur_r.append("neighbor")

        # Filter by type & sort deterministically
        scored_nodes: List[Tuple[Node, float]] = []
        for nid, final_score in total_scores.items():
            node = self.nodes.get(nid)
            if not node or node.status == "superseded":
                continue
            if filter_type and node.type != filter_type:
                continue
            scored_nodes.append((node, final_score))

        scored_nodes.sort(
            key=lambda item: (
                -round(item[1], 6),
                -((1 if item[0].symbols else 0) + (1 if self.degrees.get(item[0].id, 0) > 0 else 0)),
                -round(base_scores.get(item[0].id, 0.0), 6),
                item[0].id,
            )
        )

        # Prune weak long-tail noise beyond top 8 matches when a strong signal exists
        if len(scored_nodes) > 8 and scored_nodes[0][1] >= 25.0:
            min_tail = max(4.0, scored_nodes[0][1] * 0.08)
            scored_nodes = [
                item for idx, item in enumerate(scored_nodes)
                if idx < 8 or item[1] >= min_tail
            ]

        self.last_match_reasons = reasons_map

        # Token budget estimation & prioritized edge attachment
        top_items: List[Tuple[Node, float, List[Edge]]] = []
        used_chars = 0
        budget_chars = max(0, int(token_budget * 4)) if token_budget is not None else 0
        self.last_budget_chars = budget_chars
        self.last_edges_omitted = {}

        max_results = max(1, top_k)
        edge_cap = (3 if budget_chars <= 3000 else 5) if budget_chars else None

        for node, score in scored_nodes:
            if len(top_items) >= max_results:
                break
            all_connected = self._prioritize_edges(node.id, self.incident_edges.get(node.id, []))
            if edge_cap is not None and len(all_connected) > edge_cap:
                chosen_edges = all_connected[:edge_cap]
                self.last_edges_omitted[node.id] = len(all_connected) - edge_cap
            else:
                chosen_edges = all_connected
                self.last_edges_omitted[node.id] = 0

            sym_chars = sum(len(s) + 3 for s in node.symbols[:8]) if node.symbols else 0
            edge_chars = len(chosen_edges) * 55
            estimated_chars = len(node.id) + len(node.title) + len(node.summary) + sym_chars + edge_chars + 48

            if budget_chars:
                if top_items and (used_chars + estimated_chars > budget_chars):
                    break
                if not top_items and (used_chars + estimated_chars > budget_chars):
                    if chosen_edges:
                        self.last_edges_omitted[node.id] += len(chosen_edges)
                        chosen_edges = []
                        estimated_chars = len(node.id) + len(node.title) + len(node.summary) + 48

            top_items.append((node, score, chosen_edges))
            used_chars += estimated_chars

        return top_items


# ============================================================================
# INDEX DIGEST GENERATION
# ============================================================================

def calculate_central_nodes(
    nodes: Dict[str, Node],
    edges: List[Edge],
    top_n: int = 10,
) -> List[Tuple[Node, int]]:
    """Calculate top central active nodes excluding superseded endpoints."""
    active_ids = {nid for nid, n in nodes.items() if n.status != "superseded"}
    degrees: Dict[str, int] = {nid: 0 for nid in active_ids}
    for e in edges:
        if not e.deleted and e.src in active_ids and e.dst in active_ids:
            degrees[e.src] += 1
            degrees[e.dst] += 1

    active_items = [
        (n, degrees.get(n.id, 0))
        for n in nodes.values()
        if n.status == "active"
    ]
    active_items.sort(key=lambda item: (item[1], item[0].updated, item[0].id), reverse=True)
    return active_items[:top_n]


def detect_main_modules(project_root: Path, nodes: Dict[str, Node]) -> List[Tuple[str, int]]:
    """Detect top-level directories containing the most active/stale file nodes."""
    dir_counts: Dict[str, int] = {}
    for node in nodes.values():
        if node.type == "file" and node.path and node.status != "superseded":
            parts = PurePosixPath(node.path).parts
            if len(parts) > 1:
                top_dir = parts[0]
                dir_counts[top_dir] = dir_counts.get(top_dir, 0) + 1
            else:
                dir_counts["(root)"] = dir_counts.get("(root)", 0) + 1

    sorted_dirs = sorted(dir_counts.items(), key=lambda x: (-x[1], x[0]))
    return sorted_dirs[:5]


def generate_index_content(
    project_root: Path,
    config: BrainConfig,
    nodes: Dict[str, Node],
    edges: List[Edge],
) -> str:
    """
    Generate INDEX.md digest strictly <= MAX_INDEX_CHARACTERS (~2000 tokens).
    Preserves all 8 required headings, excludes superseded decisions/files,
    includes ## Brain Health & ## Open Bugs, and caps stale/summary lists upfront O(1).
    """
    now_str = iso_now()

    active_count = sum(1 for n in nodes.values() if n.status == "active")
    stale_nodes = [n for n in nodes.values() if n.status == "stale"]
    needs_sum = [n for n in nodes.values() if n.needs_summary and n.status != "superseded"]
    decisions = [n for n in nodes.values() if n.type == "decision" and n.status != "superseded"]
    bugs = [n for n in nodes.values() if n.type == "bug" and n.status == "active"]
    tasks = [n for n in nodes.values() if n.type == "task" and n.status == "active"]

    # Section 1: Project Description & Brain Health
    desc = config.description or infer_project_description(project_root)
    sec1 = [
        "# Project Brain Index",
        f"*Generated: {now_str}*",
        "",
        "## Description",
        desc,
        "",
        "## Brain Health",
        f"Active: {active_count} | Stale: {len(stale_nodes)} | Open Bugs: {len(bugs)} | Open Tasks: {len(tasks)} | Decisions: {len(decisions)}",
        "",
    ]

    # Section 2: Main Modules
    main_modules = detect_main_modules(project_root, nodes)
    sec2 = ["## Main Modules"]
    if main_modules:
        for mod, count in main_modules:
            sec2.append(f"- **{mod}/** ({count} files)")
    else:
        sec2.append("- (Flat project structure)")
    sec2.append("")

    # Section 3: Central Nodes
    central = calculate_central_nodes(nodes, edges, top_n=10)
    sec3 = ["## Central Nodes"]
    if central:
        for n, deg in central:
            summary_disp = f": {n.summary[:120]}" if n.summary else ""
            sec3.append(f"- `{n.id}` ({n.type}, {deg} links){summary_disp}")
    else:
        sec3.append("- No central nodes indexed.")
    sec3.append("")

    # Section 4: Recent Decisions (last 5 active, non-superseded)
    decisions.sort(key=lambda n: n.created, reverse=True)
    sec4 = ["## Recent Decisions"]
    if decisions:
        for d in decisions[:5]:
            sec4.append(f"- **{d.title}** (`{d.id}`): {d.summary}")
    else:
        sec4.append("- No recorded decisions.")
    sec4.append("")

    # Section 5: Stale Nodes (upfront O(1) cap at 20 items + footer)
    stale_nodes.sort(key=lambda n: n.updated, reverse=True)
    sec5 = ["## Stale Files (Need Re-reading)"]
    if stale_nodes:
        cap = 20
        for s in stale_nodes[:cap]:
            sec5.append(f"- `{s.id}` ({s.path or s.title})")
        if len(stale_nodes) > cap:
            sec5.append(f"- ... and {len(stale_nodes) - cap} more stale files (run `brain sync`)")
    else:
        sec5.append("- None. All indexed files are fresh.")
    sec5.append("")

    # Section 6: Nodes Needing Summary (upfront O(1) cap at 20 items + footer)
    needs_sum.sort(key=lambda n: n.created, reverse=True)
    sec6 = ["## Nodes Needing Summary"]
    if needs_sum:
        cap = 20
        for ns in needs_sum[:cap]:
            sec6.append(f"- `{ns.id}` ({ns.path or ns.title})")
        if len(needs_sum) > cap:
            sec6.append(f"- ... and {len(needs_sum) - cap} more nodes needing summary")
    else:
        sec6.append("- None. All nodes are summarized.")
    sec6.append("")

    # Section 7: Open Tasks
    tasks.sort(key=lambda n: n.created, reverse=True)
    sec7 = ["## Open Tasks"]
    if tasks:
        for t in tasks[:15]:
            sec7.append(f"- [ ] **{t.title}** (`{t.id}`): {t.summary}")
        if len(tasks) > 15:
            sec7.append(f"- ... and {len(tasks) - 15} more open tasks")
    else:
        sec7.append("- None.")
    sec7.append("")

    # Section 8: Open Bugs
    bugs.sort(key=lambda n: n.created, reverse=True)
    sec8 = ["## Open Bugs"]
    if bugs:
        for b in bugs[:10]:
            sec8.append(f"- [!] **{b.title}** (`{b.id}`): {b.summary}")
        if len(bugs) > 10:
            sec8.append(f"- ... and {len(bugs) - 10} more open bugs")
    else:
        sec8.append("- None.")
    sec8.append("")

    sections: List[List[str]] = [sec1, sec2, sec3, sec4, sec5, sec6, sec7, sec8]

    # Trim lowest-priority items from bottom while preserving core 8 headings when possible
    while True:
        full_text = "\n".join("\n".join(s) for s in sections)
        if len(full_text) <= MAX_INDEX_CHARACTERS or len(sections) <= 1:
            break

        lowest_sec = sections[-1]
        if len(lowest_sec) > 3:
            lowest_sec.pop(-2)
        else:
            sections.pop()

    if len(full_text) > MAX_INDEX_CHARACTERS:
        full_text = full_text[:MAX_INDEX_CHARACTERS - 20] + "\n\n*(Truncated)*\n"

    return full_text


# ============================================================================
# EMBEDDED INTERACTIVE GRAPH VIEWER (XSS-SAFE FALLBACK)
# ============================================================================

EMBEDDED_VIEWER_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>Project Brain — Knowledge Graph</title>
  <style>
    body { background: #0b0f19; color: #f3f4f6; font-family: system-ui, -apple-system, sans-serif; margin: 0; padding: 24px; }
    h1 { color: #38bdf8; font-size: 22px; margin-bottom: 8px; }
    #stats { font-size: 13px; color: #9ca3af; margin-bottom: 16px; }
    .search { width: 100%; max-width: 480px; padding: 8px 12px; background: #1e293b; border: 1px solid #334155; border-radius: 6px; color: #fff; margin-bottom: 20px; font-size: 14px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 14px; }
    .card { background: #111827; border: 1px solid #1f2937; border-radius: 8px; padding: 14px; }
    .badge { display: inline-block; padding: 2px 7px; border-radius: 4px; font-size: 11px; font-weight: 600; text-transform: uppercase; margin-right: 6px; }
    .file { background: #0369a1; } .decision { background: #047857; } .thought { background: #7e22ce; } .task { background: #c2410c; } .bug { background: #b91c1c; } .concept { background: #0f766e; }
    .node-title { font-weight: 600; font-size: 15px; margin-bottom: 4px; }
    .node-id { font-family: monospace; font-size: 12px; color: #9ca3af; word-break: break-all; }
    .summary { font-size: 13px; color: #e2e8f0; margin-top: 8px; }
  </style>
</head>
<body>
  <h1>Project Brain — Knowledge Graph</h1>
  <div id="stats">Loading graph data...</div>
  <input type="text" id="filter" class="search" placeholder="Filter nodes by keyword, ID, or title...">
  <div id="nodes-grid" class="grid"></div>
  <script>
    let allNodes = [];
    const ALLOWED_TYPES = new Set(['file', 'module', 'concept', 'decision', 'thought', 'task', 'bug', 'test']);
    fetch('/api/graph?limit=1000').then(r => r.json()).then(data => {
      allNodes = data.nodes || [];
      document.getElementById('stats').textContent = `${allNodes.length} nodes, ${(data.edges||[]).length} edges`;
      render(allNodes);
    });
    function render(nodes) {
      const container = document.getElementById('nodes-grid');
      container.textContent = '';
      nodes.forEach(n => {
        const c = document.createElement('div');
        c.className = 'card';
        const badge = document.createElement('span');
        const safeType = ALLOWED_TYPES.has(n.type) ? n.type : 'concept';
        badge.className = 'badge ' + safeType;
        badge.textContent = String(n.type || '');
        const title = document.createElement('span');
        title.className = 'node-title';
        title.textContent = String(n.title || n.id || '');
        const nid = document.createElement('div');
        nid.className = 'node-id';
        nid.textContent = String(n.id || '');
        const sum = document.createElement('div');
        sum.className = 'summary';
        if (n.summary) {
          sum.textContent = String(n.summary);
        } else {
          const em = document.createElement('em');
          em.textContent = 'No summary provided.';
          sum.appendChild(em);
        }
        c.appendChild(badge);
        c.appendChild(title);
        c.appendChild(nid);
        c.appendChild(sum);
        container.appendChild(c);
      });
    }
    document.getElementById('filter').addEventListener('input', e => {
      const q = e.target.value.toLowerCase().trim();
      const filtered = allNodes.filter(n => (n.title||'').toLowerCase().includes(q) || (n.summary||'').toLowerCase().includes(q) || n.id.toLowerCase().includes(q));
      render(filtered);
    });
  </script>
</body>
</html>
"""


# ============================================================================
# HTTP REQUEST HANDLER FOR SERVE
# ============================================================================

class BrainViewerHandler(http.server.BaseHTTPRequestHandler):
    """
    HTTP server request handler for project-brain:
    - GET /: Serves assets/viewer.html or XSS-safe embedded viewer
    - GET /api/graph: Serves JSON nodes, edges, deleted_edges, pagination & ?since=
    - GET /api/stats: Serves JSON overview statistics
    """

    storage: BrainStorage
    skill_dir: Path
    _graph_cache_lock = threading.Lock()
    _graph_cache: Optional[Tuple[Optional[List[int]], Optional[List[int]], Dict[str, Node], List[Edge], List[Dict[str, Any]], List[Dict[str, Any]]]] = None

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress default HTTP access logging for clean terminal output."""
        pass

    def _get_cached_graph(self) -> Tuple[Dict[str, Node], List[Edge], List[Dict[str, Any]], List[Dict[str, Any]]]:
        nsig = _file_sig(self.storage.nodes_path)
        esig = _file_sig(self.storage.edges_path)
        with self._graph_cache_lock:
            cached = self._graph_cache
            if cached is not None and cached[0] == nsig and cached[1] == esig:
                return cached[2], cached[3], cached[4], cached[5]

        nodes_dict = self.storage.read_nodes()
        edges_list = self.storage.read_edges()
        nodes_dicts = [n.to_dict() for n in nodes_dict.values()]
        edges_dicts = [e.to_dict() for e in edges_list]
        nsig2 = _file_sig(self.storage.nodes_path)
        esig2 = _file_sig(self.storage.edges_path)
        with self._graph_cache_lock:
            type(self)._graph_cache = (nsig2, esig2, nodes_dict, edges_list, nodes_dicts, edges_dicts)
        return nodes_dict, edges_list, nodes_dicts, edges_dicts

    def send_security_and_cors_headers(self) -> None:
        """Emit loopback CORS headers and security headers."""
        self.send_header("X-Content-Type-Options", "nosniff")
        origin = self.headers.get("Origin")
        if origin:
            parsed_origin = urllib.parse.urlparse(origin)
            if parsed_origin.hostname in ("127.0.0.1", "localhost", "::1"):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self) -> None:
        """Handle CORS pre-flight requests."""
        self.send_response(204)
        self.send_security_and_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        """Handle GET requests for static viewer and API endpoints."""
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path
        query = urllib.parse.parse_qs(parsed_url.query)

        if path in ("/", "/index.html"):
            self._handle_root()
        elif path == "/api/graph":
            self._handle_api_graph(query)
        elif path == "/api/stats":
            self._handle_api_stats()
        else:
            self.send_response(404)
            self.send_security_and_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps({"error": "Not Found"}).encode("utf-8"))

    def _handle_root(self) -> None:
        viewer_path = self.skill_dir / "assets" / "viewer.html"
        html_content = EMBEDDED_VIEWER_HTML
        if viewer_path.is_file():
            try:
                html_content = viewer_path.read_text(encoding="utf-8")
            except OSError:
                html_content = EMBEDDED_VIEWER_HTML

        data = html_content.encode("utf-8")
        self.send_response(200)
        self.send_security_and_cors_headers()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle_api_graph(self, query: Dict[str, List[str]]) -> None:
        nodes_dict, edges_list, nodes_dicts, edges_dicts = self._get_cached_graph()

        since_raw = query.get("since", [None])[0]
        since_dt = parse_timestamp_utc(since_raw) if since_raw else None
        node_id = query.get("node_id", [None])[0]
        try:
            depth = max(0, int(query.get("depth", ["0"])[0]))
        except (TypeError, ValueError):
            depth = 0
        try:
            offset = max(0, int(query.get("offset", ["0"])[0]))
        except (TypeError, ValueError):
            offset = 0
        try:
            limit = min(5000, max(1, int(query.get("limit", ["500"])[0])))
        except (TypeError, ValueError):
            limit = 500

        deleted_edges: List[Dict[str, Any]] = []
        if since_dt is not None:
            filtered_nodes = [
                nd for nd in nodes_dicts
                if (
                    ((dt_u := parse_timestamp_utc(nd.get("updated"))) is not None and dt_u >= since_dt)
                    or ((dt_c := parse_timestamp_utc(nd.get("created"))) is not None and dt_c >= since_dt)
                )
            ]
            filtered_edges = [
                ed for ed in edges_dicts
                if (dt_e := parse_timestamp_utc(ed.get("created"))) is not None and dt_e >= since_dt
            ]
            deleted_edges = self.storage.read_edge_tombstones_since(since_dt)
        else:
            filtered_nodes = list(nodes_dicts)
            filtered_edges = list(edges_dicts)

        if node_id:
            allowed_ids = {node_id} if node_id in nodes_dict else set()
            frontier = set(allowed_ids)
            for _ in range(depth):
                neighbors: Set[str] = set()
                for edge in edges_list:
                    if edge.src in frontier:
                        neighbors.add(edge.dst)
                    if edge.dst in frontier:
                        neighbors.add(edge.src)
                next_ids = frontier | neighbors
                if next_ids == frontier:
                    break
                frontier = next_ids
                allowed_ids = next_ids
            filtered_nodes = [n for n in filtered_nodes if n["id"] in allowed_ids]
            filtered_edges = [
                e for e in filtered_edges if e["src"] in allowed_ids and e["dst"] in allowed_ids
            ]

        filtered_nodes.sort(key=lambda item: item["id"])
        total = len(filtered_nodes)
        page_nodes = filtered_nodes[offset:offset + limit]
        visible_ids = {n["id"] for n in page_nodes}
        has_more = (offset + len(page_nodes)) < total
        next_offset = (offset + len(page_nodes)) if has_more else None

        # On incremental polls (`since_dt is not None`) keep edges created since `since`
        # even when endpoints weren't updated; on full paginated reads emit edges owned
        # by `src in visible_ids` so cross-page edges aren't silently dropped.
        if since_dt is None and not node_id:
            if has_more or offset > 0:
                page_edges = [e for e in filtered_edges if e["src"] in visible_ids]
            else:
                page_edges = filtered_edges
        elif node_id:
            page_edges = [e for e in filtered_edges if e["src"] in visible_ids]
        else:
            page_edges = filtered_edges

        payload = {
            "deleted_edges": deleted_edges,
            "edges": page_edges,
            "has_more": has_more,
            "limit": limit,
            "next_offset": next_offset,
            "nodes": page_nodes,
            "offset": offset,
            "session_id": GLOBAL_SESSION_ID,
            "timestamp": iso_now(),
            "total": total,
        }

        data = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(200)
        self.send_security_and_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle_api_stats(self) -> None:
        nodes, edges, _, _ = self._get_cached_graph()

        counts_by_type: Dict[str, int] = {}
        counts_by_status: Dict[str, int] = {}

        for n in nodes.values():
            counts_by_type[n.type] = counts_by_type.get(n.type, 0) + 1
            counts_by_status[n.status] = counts_by_status.get(n.status, 0) + 1

        payload = {
            "counts_by_status": counts_by_status,
            "counts_by_type": counts_by_type,
            "total_edges": len(edges),
            "total_nodes": len(nodes),
        }

        data = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
        self.send_response(200)
        self.send_security_and_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


# ============================================================================
# SHARED GRAPH MUTATION HELPERS
# ============================================================================

def _parse_link_argument(raw_link: str) -> Tuple[str, str]:
    """Parse '--link' string in format 'node_id' or 'node_id:edge_type'."""
    raw_link = raw_link.strip()
    if ":" in raw_link:
        prefix, suffix = raw_link.rsplit(":", 1)
        if suffix in VALID_EDGE_TYPES:
            return (prefix, suffix)
    return (raw_link, "relates_to")


def _parse_tags_arg(raw_tags: Optional[Union[str, List[str]]]) -> List[str]:
    """Normalize comma-separated or list-based tags."""
    if not raw_tags:
        return []
    items = [raw_tags] if isinstance(raw_tags, str) else list(raw_tags)
    tags: List[str] = []
    seen: Set[str] = set()
    for item in items:
        for part in str(item).split(","):
            clean = part.strip()
            if clean and clean not in seen:
                seen.add(clean)
                tags.append(clean)
    return tags


def _resolve_file_path_arg(raw_arg: str, root: Path) -> Tuple[str, Path]:
    """Normalize a touch/context file path argument, stripping leading 'file:' prefix."""
    cleaned = raw_arg.strip()
    if cleaned.startswith("file:"):
        cleaned = cleaned[5:]
    p = Path(cleaned)
    if p.is_absolute():
        try:
            rel_path = p.resolve().relative_to(root.resolve()).as_posix()
            full_path = p.resolve()
        except ValueError:
            rel_path = p.as_posix()
            full_path = p
    else:
        rel_path = _strip_rel_prefix(cleaned)
        full_path = (root / rel_path).resolve()
    return rel_path, full_path


def _normalize_link_target(
    raw_target: str,
    edge_type: str,
    nodes: Dict[str, Node],
    root: Path,
    now_str: str,
    stub_nodes_out: List[Node],
) -> str:
    """
    Normalize link target IDs:
    - Raw relative file paths ('src/app.py') -> 'file:src/app.py'.
    - Missing 'concept:...' targets auto-create stub concept nodes (preserves tests & lint cleanliness).
    - Missing 'file:...' targets that exist on disk auto-create a file node; missing everywhere raise BrainValidationError.
    """
    target_id = raw_target.strip()
    if target_id in nodes:
        return target_id

    known_prefixes = ("file:", "concept:", "decision:", "thought:", "task:", "bug:", "module:", "test:")
    if not target_id.startswith(known_prefixes):
        rel = _strip_rel_prefix(target_id)
        cand_file_id = f"file:{rel}"
        if cand_file_id in nodes or (root / rel).is_file():
            target_id = cand_file_id

    if target_id in nodes:
        return target_id

    if target_id.startswith("concept:"):
        slug_part = target_id.split(":", 1)[1]
        stub = Node(
            id=target_id,
            type="concept",
            title=slug_part.replace("-", " ").replace("_", " ").title() or target_id,
            summary=f"Concept node for {slug_part}.",
            status="active",
            needs_summary=False,
            created=now_str,
            updated=now_str,
            session_id=GLOBAL_SESSION_ID,
            summary_source="auto",
        )
        nodes[target_id] = stub
        stub_nodes_out.append(stub)
        return target_id

    if target_id.startswith("file:"):
        rel = target_id[5:]
        full_path = (root / rel).resolve()
        if full_path.is_file():
            sha1 = compute_file_sha1(full_path)
            syms = extract_file_symbols(full_path)
            summ = generate_file_summary(file_path=full_path, symbols=syms)
            stub = Node(
                id=target_id,
                type="file",
                title=full_path.name,
                path=rel,
                sha1=sha1,
                summary=summ,
                status="active",
                needs_summary=False,
                created=now_str,
                updated=now_str,
                session_id=GLOBAL_SESSION_ID,
                symbols=syms,
                summary_source="auto",
            )
            nodes[target_id] = stub
            stub_nodes_out.append(stub)
            return target_id

    if edge_type != "supersedes":
        raise BrainValidationError(f"Link target node '{target_id}' does not exist in graph or on disk.")
    return target_id


def _reconcile_file_imports(
    node_id: str,
    extracted_imports: Sequence[str],
    old_imports: Set[str],
    now_str: str,
) -> List[Edge]:
    """Diff old vs extracted outgoing imports edges, returning new edges and deleted tombstones."""
    new_set = set(extracted_imports)
    diff_edges: List[Edge] = []
    for dst in sorted(new_set - old_imports):
        diff_edges.append(Edge(src=node_id, dst=dst, type="imports", weight=1.0, created=now_str))
    for dst in sorted(old_imports - new_set):
        diff_edges.append(Edge(src=node_id, dst=dst, type="imports", weight=0.0, created=now_str, deleted=True))
    return diff_edges


def _build_old_imports_map(edges: Iterable[Edge]) -> Dict[str, Set[str]]:
    """Map src node_id -> set of dst node_ids for active 'imports' edges."""
    out: Dict[str, Set[str]] = {}
    for e in edges:
        if not e.deleted and e.type == "imports":
            out.setdefault(e.src, set()).add(e.dst)
    return out


# ============================================================================
# CLI COMMAND IMPLEMENTATIONS
# ============================================================================

def cmd_init(args: argparse.Namespace) -> int:
    """
    CLI: init
    Initialize .brain/ storage, inject concise BRAIN block into agent docs,
    update .gitignore with .brain/*.lock and .brain/.cache.json, and bootstrap scan+digest.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    dry_run = bool(getattr(args, "dry_run", False))
    no_injection = bool(getattr(args, "no_instruction_injection", False))
    skip_bootstrap = bool(getattr(args, "skip_bootstrap", False))
    agent = getattr(args, "agent", "all")

    if not dry_run:
        storage.ensure_brain_dir()
        if not storage.config_path.exists():
            storage.save_config(BrainConfig())
        if not storage.nodes_path.exists():
            atomic_write_text(storage.nodes_path, "")
        if not storage.edges_path.exists():
            atomic_write_text(storage.edges_path, "")

    skill_dir = find_skill_dir()
    agent_block_path = skill_dir / "assets" / "agent-block.md"
    block_template = DEFAULT_AGENT_BLOCK
    if agent_block_path.is_file():
        try:
            block_template = agent_block_path.read_text(encoding="utf-8")
        except OSError as err:
            raise BrainStorageError(f"Could not read agent block {agent_block_path}: {err}") from err

    brain_script = Path(__file__).resolve()
    try:
        rel_brain = brain_script.relative_to(root).as_posix()
    except ValueError:
        try:
            rel_brain = os.path.relpath(brain_script, root).replace("\\", "/")
        except ValueError:
            rel_brain = brain_script.as_posix()

    injected_block = block_template.replace("{{BRAIN_PATH}}", rel_brain).strip()

    all_targets = [
        ("codex", "AGENTS.md"),
        ("gemini", "GEMINI.md"),
        ("copilot", PurePosixPath(".github/copilot-instructions.md").as_posix()),
    ]
    if no_injection:
        target_rel_files: List[str] = []
    elif agent == "all":
        target_rel_files = [rel for _, rel in all_targets]
    else:
        target_rel_files = [rel for agent_name, rel in all_targets if agent_name == agent]
    injected_files: List[str] = []

    marker_regex = re.compile(
        r"<!--\s*BRAIN:START.*?<!--\s*BRAIN:END\s*-->",
        re.DOTALL | re.IGNORECASE,
    )

    for target_rel in target_rel_files:
        target_path = root / target_rel
        content = ""
        if target_path.is_file():
            try:
                content = target_path.read_text(encoding="utf-8")
            except OSError as err:
                raise BrainStorageError(f"Could not read instruction file {target_path}: {err}") from err

        if marker_regex.search(content):
            new_content = marker_regex.sub(injected_block, content)
        elif content.strip():
            new_content = content.rstrip() + "\n\n" + injected_block + "\n"
        else:
            new_content = injected_block + "\n"

        if not dry_run:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(target_path, new_content)
        injected_files.append(target_rel)

    # Update .gitignore with .brain/*.lock and .brain/.cache.json idempotently
    gi_path = root / ".gitignore"
    needed_entries = [".brain/*.lock", ".brain/.cache.json"]
    gi_updated = False

    if gi_path.exists():
        try:
            gi_content = gi_path.read_text(encoding="utf-8")
            existing_lines = {ln.strip() for ln in gi_content.splitlines()}
            to_add: List[str] = []
            for entry in needed_entries:
                if entry == ".brain/*.lock" and ("*.lock" in existing_lines or entry in existing_lines):
                    continue
                if entry not in existing_lines:
                    to_add.append(entry)
            if to_add:
                if not dry_run:
                    prefix = gi_content.rstrip("\n") + ("\n" if gi_content.strip() else "")
                    atomic_write_text(gi_path, prefix + "\n".join(to_add) + "\n")
                gi_updated = True
        except OSError as err:
            raise BrainStorageError(f"Could not read {gi_path}: {err}") from err
    else:
        if not dry_run:
            try:
                atomic_write_text(gi_path, "\n".join(needed_entries) + "\n")
            except OSError as err:
                raise BrainStorageError(f"Could not write {gi_path}: {err}") from err
        gi_updated = True

    bootstrap = {"scan": "skipped", "digest": "skipped"}
    if not dry_run and not skip_bootstrap:
        try:
            scan_args = argparse.Namespace(root=args.root, json=False)
            with contextlib.redirect_stdout(io.StringIO()):
                scan_result = cmd_scan(scan_args)
            bootstrap["scan"] = "ok" if scan_result == 0 else "failed"
            if scan_result == 0:
                digest_args = argparse.Namespace(root=args.root, json=False)
                with contextlib.redirect_stdout(io.StringIO()):
                    digest_result = cmd_digest(digest_args)
                bootstrap["digest"] = "ok" if digest_result == 0 else "failed"
        except Exception as err:
            raise BrainStorageError(f"Automatic bootstrap failed: {err}") from err

    res = {
        "brain_dir": storage.brain_dir.as_posix(),
        "bootstrap": bootstrap,
        "dry_run": dry_run,
        "gitignore_updated": gi_updated,
        "injected_files": injected_files,
        "project_root": root.as_posix(),
        "status": "ok",
    }

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        prefix = "Project Brain init dry-run" if dry_run else "Project Brain initialized"
        print(f"{prefix} at: {root}")
        print(f"Data directory: {storage.brain_dir}")
        print(f"Injected instructions into: {', '.join(injected_files)}")
        if not dry_run:
            print(f"Automatic scan: {bootstrap['scan']}")
            print(f"Automatic digest: {bootstrap['digest']}")
        if gi_updated:
            print("Updated .gitignore with '.brain/*.lock' and '.brain/.cache.json'")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """
    CLI: doctor
    Verify environment health: Python version, .brain/ writability,
    SKILL.md discovery, marker conflicts, stale locks, and JSONL syntax.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    issues: List[Dict[str, str]] = []
    checks: List[Dict[str, Any]] = []

    py_ok = sys.version_info >= (3, 10)
    ver_str = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    checks.append({"check": "python_version", "detail": f"Python {ver_str}", "pass": py_ok})
    if not py_ok:
        issues.append({"check": "python_version", "message": f"Python version {ver_str} is below required 3.10+."})

    storage.ensure_brain_dir()
    writable = False
    try:
        test_file = storage.brain_dir / f".doctor_test_{secrets.token_hex(4)}"
        test_file.write_text("ok", encoding="utf-8")
        test_file.unlink()
        writable = True
    except OSError:
        writable = False

    checks.append({"check": "brain_dir_writable", "detail": storage.brain_dir.as_posix(), "pass": writable})
    if not writable:
        issues.append({"check": "brain_dir_writable", "message": f".brain directory is not writable: {storage.brain_dir}"})

    skill_dir = find_skill_dir()
    skill_ok = (skill_dir / "SKILL.md").exists()
    checks.append({"check": "skill_dir", "detail": skill_dir.as_posix(), "pass": skill_ok})
    if not skill_ok:
        issues.append({"check": "skill_dir", "message": f"SKILL.md not found relative to script at {skill_dir}"})

    target_rel_files = ["AGENTS.md", "GEMINI.md", PurePosixPath(".github/copilot-instructions.md").as_posix()]
    for rel_f in target_rel_files:
        fpath = root / rel_f
        if fpath.exists():
            try:
                content = fpath.read_text(encoding="utf-8")
                start_count = len(re.findall(r"<!--\s*BRAIN:START", content, re.IGNORECASE))
                end_count = len(re.findall(r"<!--\s*BRAIN:END", content, re.IGNORECASE))
                if start_count != end_count:
                    issues.append({
                        "check": "marker_mismatch",
                        "message": f"Marker count mismatch in {rel_f}: {start_count} START vs {end_count} END.",
                    })
                if start_count > 1:
                    issues.append({
                        "check": "duplicate_markers",
                        "message": f"Multiple BRAIN marker blocks detected in {rel_f} ({start_count} blocks).",
                    })
            except OSError as err:
                issues.append({"check": "file_read_error", "message": f"Could not read {rel_f}: {err}"})

    now = time.time()
    for lock_path in (storage.nodes_lock_path, storage.edges_lock_path):
        if lock_path.exists():
            try:
                age = now - lock_path.stat().st_mtime
                if lock_owner_is_dead(lock_path):
                    issues.append({
                        "check": "stale_lock",
                        "message": f"Stale lock file detected: {lock_path} (recorded process is dead).",
                    })
                elif age > DEFAULT_STALE_LOCK_AGE:
                    text = lock_path.read_text(encoding="utf-8")
                    if text.strip() and "released=1" not in text and not re.search(r"^pid=(\d+)$", text, re.MULTILINE):
                        issues.append({
                            "check": "stale_lock",
                            "message": f"Stale lock file detected: {lock_path} ({age:.1f}s old).",
                        })
            except OSError as err:
                issues.append({"check": "lock_read_error", "message": f"Could not inspect lock file {lock_path}: {err}"})

    for j_path in (storage.nodes_path, storage.edges_path):
        if j_path.exists():
            i = 0
            try:
                with open(j_path, "r", encoding="utf-8") as f:
                    for i, line in enumerate(f, 1):
                        if line.strip():
                            json.loads(line)
            except Exception as err:
                issues.append({"check": "jsonl_syntax", "message": f"Corrupted JSON in {j_path} at line {i}: {err}"})

    is_healthy = len(issues) == 0
    res = {"checks": checks, "healthy": is_healthy, "issues": issues, "project_root": root.as_posix()}

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print("Project Brain Doctor Report")
        print("===========================")
        print(f"Project root: {root}")
        print(f"Status: {'HEALTHY' if is_healthy else 'ISSUES DETECTED'}\n")
        print("Checks:")
        for c in checks:
            mark = "PASS" if c["pass"] else "FAIL"
            print(f"  [{mark}] {c['check']}: {c['detail']}")
        if issues:
            print("\nIssues:")
            for iss in issues:
                print(f"  - [{iss['check']}] {iss['message']}")

    return 0 if is_healthy else 1


def _read_source_and_parse(file_path: Path) -> Tuple[Optional[bytes], Optional[str], Optional[ast.AST]]:
    """Read file bytes once; return (raw_bytes, text, py_ast) or (None, None, None) if binary/oversized."""
    if file_path.suffix.lower() in KNOWN_BINARY_EXTS:
        return None, None, None
    try:
        st = file_path.stat()
        if st.st_size > MAX_TEXT_FILE_BYTES:
            return None, None, None
        raw = file_path.read_bytes()
    except OSError:
        return None, None, None
    if b"\x00" in raw[:BINARY_CHECK_BYTES]:
        return None, None, None
    text = raw.decode("utf-8", errors="ignore")
    tree: Optional[ast.AST] = None
    if file_path.suffix.lower() == ".py":
        try:
            tree = ast.parse(text, filename=str(file_path))
        except Exception:
            tree = None
    return raw, text, tree


def cmd_scan(args: argparse.Namespace) -> int:
    """
    CLI: scan
    Walk project tree once, extract symbols/summaries/imports incrementally,
    append only genuinely new/changed nodes and diff-only import edges.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    storage.ensure_brain_dir()
    config = storage.load_config()

    matcher = GitIgnoreMatcher(root, extra_globs=config.ignore_globs)
    existing_nodes = storage.read_nodes()
    existing_edges = storage.read_edges()
    old_imports_by_src = _build_old_imports_map(existing_edges)

    cache = storage.load_cache() or {}
    file_stats: Dict[str, List[Any]] = dict(cache.get("file_stats") or {})
    cache_built_ns = int(cache.get("cache_built_ns", 0))

    walked_items = list(matcher.walk_project_files_with_stat())
    known_files: Set[str] = {rel for rel, _, _ in walked_items}
    now_str = iso_now()

    scanned_count = 0
    new_nodes_count = 0
    updated_nodes_count = 0
    total_active_imports = 0

    nodes_to_write: List[Node] = []
    edges_to_write: List[Edge] = []
    seen_rel_paths: Set[str] = set()

    for rel_path, file_path, st in walked_items:
        node_id = f"file:{rel_path}"
        existing = existing_nodes.get(node_id)
        cached_stat = file_stats.get(rel_path)

        # Stat-cache fast skip when file is already tracked & unchanged
        is_racy = abs(cache_built_ns - int(st.st_mtime_ns)) < RACY_STAT_WINDOW_NS if cache_built_ns else True
        if (
            existing is not None
            and existing.status != "superseded"
            and not is_racy
            and cached_stat is not None
            and len(cached_stat) == 3
            and int(cached_stat[0]) == int(st.st_mtime_ns)
            and int(cached_stat[1]) == int(st.st_size)
            and cached_stat[2] == existing.sha1
            and (existing.summary or "").strip()
        ):
            scanned_count += 1
            seen_rel_paths.add(rel_path)
            total_active_imports += len(old_imports_by_src.get(node_id, set()))
            continue

        raw_bytes, text, tree = _read_source_and_parse(file_path)
        if raw_bytes is None or text is None:
            known_files.discard(rel_path)
            continue

        scanned_count += 1
        seen_rel_paths.add(rel_path)
        current_sha1 = hashlib.sha1(raw_bytes).hexdigest()
        file_stats[rel_path] = [int(st.st_mtime_ns), int(st.st_size), current_sha1]

        if existing is None or existing.status == "superseded":
            symbols = extract_file_symbols(file_path, text=text, tree=tree)
            imported_ids = extract_file_imports(
                file_path, root, config, known_files=known_files, text=text, tree=tree
            )
            generated_summary, had_prose = _extract_file_summary_with_quality(
                file_path, symbols=symbols, imports=imported_ids, text=text, tree=tree
            )
            is_instr = rel_path in INSTRUCTION_DOC_PATHS
            node = Node(
                id=node_id,
                type="file",
                title=file_path.name,
                path=rel_path,
                sha1=current_sha1,
                summary=generated_summary,
                status="active",
                needs_summary=False if is_instr else (not had_prose),
                created=existing.created if existing else now_str,
                updated=now_str,
                session_id=GLOBAL_SESSION_ID,
                symbols=symbols,
                summary_source="auto",
            )
            nodes_to_write.append(node)
            new_nodes_count += 1
            old_imps = old_imports_by_src.get(node_id, set())
            edges_to_write.extend(_reconcile_file_imports(node_id, imported_ids, old_imps, now_str))
            total_active_imports += len(imported_ids)
        else:
            sha_changed = existing.sha1 != current_sha1
            needs_sum_backfill = not (existing.summary or "").strip()
            can_have_symbols = (
                not existing.symbols
                and (file_path.suffix.lower().lstrip(".") in EXT_TO_LANG_KEY or file_path.suffix.lower() in (".md", ".json"))
            )
            symbols = extract_file_symbols(file_path, text=text, tree=tree) if (sha_changed or needs_sum_backfill or can_have_symbols) else existing.symbols
            needs_sym_backfill = (not existing.symbols) and bool(symbols)

            if sha_changed or needs_sym_backfill or needs_sum_backfill:
                imported_ids = extract_file_imports(
                    file_path, root, config, known_files=known_files, text=text, tree=tree
                )
                old_imps = old_imports_by_src.get(node_id, set())
                edges_to_write.extend(_reconcile_file_imports(node_id, imported_ids, old_imps, now_str))
                total_active_imports += len(imported_ids)

                if sha_changed or existing.summary_source == "auto" or needs_sum_backfill:
                    auto_sum, had_prose = _extract_file_summary_with_quality(
                        file_path, symbols=symbols, imports=imported_ids, text=text, tree=tree
                    )
                else:
                    auto_sum, had_prose = existing.summary, True

                new_summary = existing.summary if (existing.summary and existing.summary_source == "manual" and not sha_changed) else (
                    auto_sum if (sha_changed and existing.summary_source == "auto") or needs_sum_backfill else existing.summary or auto_sum
                )
                new_source = "manual" if (existing.summary and existing.summary_source == "manual") else "auto"
                new_status = "stale" if sha_changed else existing.status
                is_instr = rel_path in INSTRUCTION_DOC_PATHS
                new_needs_sum = False if is_instr else (True if sha_changed else (existing.needs_summary if existing.summary else not had_prose))

                node = Node(
                    id=existing.id,
                    type="file",
                    title=existing.title or file_path.name,
                    summary=new_summary,
                    path=rel_path,
                    sha1=current_sha1,
                    tags=existing.tags,
                    status=new_status,
                    needs_summary=new_needs_sum,
                    created=existing.created,
                    updated=now_str if sha_changed else existing.updated,
                    session_id=GLOBAL_SESSION_ID if sha_changed else existing.session_id,
                    symbols=symbols,
                    summary_source=new_source,
                )
                nodes_to_write.append(node)
                if sha_changed:
                    updated_nodes_count += 1
            else:
                total_active_imports += len(old_imports_by_src.get(node_id, set()))

    # Mark disappeared tracked files superseded and prune their imports
    for nid, existing in existing_nodes.items():
        if existing.type == "file" and existing.path and existing.status != "superseded":
            if existing.path not in seen_rel_paths:
                full_p = root / existing.path
                if not full_p.is_file():
                    nodes_to_write.append(dataclasses.replace(
                        existing,
                        status="superseded",
                        sha1=None,
                        needs_summary=False,
                        updated=now_str,
                        session_id=GLOBAL_SESSION_ID,
                    ))
                    updated_nodes_count += 1
                    edges_to_write.extend(_reconcile_file_imports(nid, [], old_imports_by_src.get(nid, set()), now_str))
                    file_stats.pop(existing.path, None)

    storage.append_nodes(nodes_to_write)
    storage.append_edges(edges_to_write)
    if nodes_to_write or edges_to_write or file_stats != cache.get("file_stats"):
        storage.update_cache_parts(file_stats=file_stats)

    res = {
        "edges_found": total_active_imports,
        "new_nodes": new_nodes_count,
        "scanned_files": scanned_count,
        "status": "ok",
        "updated_nodes": updated_nodes_count,
    }

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Scan complete: {scanned_count} files indexed.")
        print(f"  New nodes: {new_nodes_count}")
        print(f"  Updated nodes: {updated_nodes_count}")
        print(f"  Import edges found: {total_active_imports}")

    return 0


def _run_sync_internal(root: Path, storage: BrainStorage, config: BrainConfig) -> Dict[str, List[str]]:
    """
    Core stat-first sync logic shared by `sync` and `wake`:
    - Checks known_paths and stat cache BEFORE opening/hashing/is_binary_file.
    - Resurrects re-created deleted files as `new`.
    - Extracts symbols, clean auto-summary, and diff-updates `imports` edges for new & modified files.
    - Preserves `needs_summary=True` on newly discovered and modified files.
    """
    matcher = GitIgnoreMatcher(root, extra_globs=config.ignore_globs)
    nodes = storage.read_nodes()
    edges = storage.read_edges()
    old_imports_by_src = _build_old_imports_map(edges)

    cache = storage.load_cache() or {}
    file_stats: Dict[str, List[Any]] = dict(cache.get("file_stats") or {})
    cache_built_ns = int(cache.get("cache_built_ns", 0))
    now_str = iso_now()

    stale_files: List[str] = []
    deleted_files: List[str] = []
    new_files: List[str] = []
    updated_nodes: List[Node] = []
    edges_to_write: List[Edge] = []

    walked_items = list(matcher.walk_project_files_with_stat())
    disk_map: Dict[str, Tuple[Path, os.stat_result]] = {rel: (fp, st) for rel, fp, st in walked_items}
    known_files: Set[str] = set(disk_map.keys())

    file_nodes_by_path: Dict[str, Node] = {}
    for node in nodes.values():
        if node.type == "file" and node.path:
            file_nodes_by_path[node.path] = node

    # 1. Check existing tracked file nodes against disk
    for rel_path, node in file_nodes_by_path.items():
        disk_entry = disk_map.get(rel_path)
        if disk_entry is None:
            full_path = root / rel_path
            if not full_path.exists() or not full_path.is_file():
                if node.status != "superseded":
                    updated_nodes.append(dataclasses.replace(
                        node,
                        status="superseded",
                        sha1=None,
                        needs_summary=False,
                        updated=now_str,
                        session_id=GLOBAL_SESSION_ID,
                    ))
                    deleted_files.append(rel_path)
                    edges_to_write.extend(
                        _reconcile_file_imports(node.id, [], old_imports_by_src.get(node.id, set()), now_str)
                    )
                    file_stats.pop(rel_path, None)
                continue
            try:
                st = full_path.stat()
            except OSError:
                continue
            disk_entry = (full_path, st)

        file_path, st = disk_entry

        # Resurrect deleted/superseded files that reappeared on disk as `new`
        if node.status == "superseded":
            raw_bytes, text, tree = _read_source_and_parse(file_path)
            if raw_bytes is None or text is None:
                continue
            current_sha1 = hashlib.sha1(raw_bytes).hexdigest()
            symbols = extract_file_symbols(file_path, text=text, tree=tree)
            imported_ids = extract_file_imports(
                file_path, root, config, known_files=known_files, text=text, tree=tree
            )
            summary_txt = generate_file_summary(file_path, symbols=symbols, imports=imported_ids, text=text, tree=tree)
            file_stats[rel_path] = [int(st.st_mtime_ns), int(st.st_size), current_sha1]
            updated_nodes.append(Node(
                id=node.id,
                type="file",
                title=file_path.name,
                path=rel_path,
                sha1=current_sha1,
                summary=summary_txt,
                tags=node.tags,
                status="active",
                needs_summary=True,
                created=node.created,
                updated=now_str,
                session_id=GLOBAL_SESSION_ID,
                symbols=symbols,
                summary_source="auto",
            ))
            edges_to_write.extend(
                _reconcile_file_imports(node.id, imported_ids, old_imports_by_src.get(node.id, set()), now_str)
            )
            new_files.append(rel_path)
            continue

        # Fast stat-cache check before hashing
        cached_stat = file_stats.get(rel_path)
        is_racy = abs(cache_built_ns - int(st.st_mtime_ns)) < RACY_STAT_WINDOW_NS if cache_built_ns else True
        if (
            not is_racy
            and cached_stat is not None
            and len(cached_stat) == 3
            and int(cached_stat[0]) == int(st.st_mtime_ns)
            and int(cached_stat[1]) == int(st.st_size)
            and cached_stat[2] == node.sha1
        ):
            continue

        current_sha1 = compute_file_sha1(file_path)
        file_stats[rel_path] = [int(st.st_mtime_ns), int(st.st_size), current_sha1]

        if current_sha1 != node.sha1:
            raw_bytes, text, tree = _read_source_and_parse(file_path)
            symbols = extract_file_symbols(file_path, text=text, tree=tree) if text is not None else node.symbols
            imported_ids = (
                extract_file_imports(file_path, root, config, known_files=known_files, text=text, tree=tree)
                if text is not None else []
            )
            if node.summary_source == "auto" or not (node.summary or "").strip():
                summary_txt = generate_file_summary(file_path, symbols=symbols, imports=imported_ids, text=text, tree=tree) if text is not None else node.summary
                sum_src = "auto"
            else:
                summary_txt = node.summary
                sum_src = node.summary_source

            updated_nodes.append(dataclasses.replace(
                node,
                status="stale",
                sha1=current_sha1,
                summary=summary_txt,
                summary_source=sum_src,
                needs_summary=True,
                updated=now_str,
                session_id=GLOBAL_SESSION_ID,
                symbols=symbols,
            ))
            edges_to_write.extend(
                _reconcile_file_imports(node.id, imported_ids, old_imports_by_src.get(node.id, set()), now_str)
            )
            stale_files.append(rel_path)

    # 2. Check disk ONLY for truly unknown paths (check known_paths BEFORE binary check!)
    for rel_path, (file_path, st) in disk_map.items():
        if rel_path in file_nodes_by_path:
            continue
        raw_bytes, text, tree = _read_source_and_parse(file_path)
        if raw_bytes is None or text is None:
            known_files.discard(rel_path)
            continue

        current_sha1 = hashlib.sha1(raw_bytes).hexdigest()
        symbols = extract_file_symbols(file_path, text=text, tree=tree)
        imported_ids = extract_file_imports(
            file_path, root, config, known_files=known_files, text=text, tree=tree
        )
        summary_txt = generate_file_summary(file_path, symbols=symbols, imports=imported_ids, text=text, tree=tree)
        file_stats[rel_path] = [int(st.st_mtime_ns), int(st.st_size), current_sha1]

        node_id = f"file:{rel_path}"
        new_node = Node(
            id=node_id,
            type="file",
            title=file_path.name,
            path=rel_path,
            sha1=current_sha1,
            summary=summary_txt,
            status="active",
            needs_summary=True,
            created=now_str,
            updated=now_str,
            session_id=GLOBAL_SESSION_ID,
            symbols=symbols,
            summary_source="auto",
        )
        updated_nodes.append(new_node)
        edges_to_write.extend(
            _reconcile_file_imports(node_id, imported_ids, old_imports_by_src.get(node_id, set()), now_str)
        )
        new_files.append(rel_path)

    if updated_nodes:
        storage.append_nodes(updated_nodes)
    if edges_to_write:
        storage.append_edges(edges_to_write)
    if updated_nodes or edges_to_write or file_stats != cache.get("file_stats"):
        storage.update_cache_parts(file_stats=file_stats)

    return {
        "deleted": sorted(deleted_files),
        "new": sorted(new_files),
        "stale": sorted(stale_files),
    }


def cmd_sync(args: argparse.Namespace) -> int:
    """
    CLI: sync
    Stat-first sync detecting stale, deleted, and new files while keeping
    plain-text stdout strictly one relative POSIX path per line for stale + new.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    config = storage.load_config()
    res = _run_sync_internal(root, storage, config)

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        for f in sorted(res["stale"] + res["new"]):
            print(f)
    return 0


def cmd_note(args: argparse.Namespace) -> int:
    """
    CLI: note --type thought|decision|bug|task --title '...' --summary '...' [--link ...] [--tags ...]
    Transactionally creates a note node with validated/normalized links and collision-safe IDs.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)

    node_type = args.type.lower()
    if node_type not in ("thought", "decision", "bug", "task"):
        raise BrainValidationError(f"Invalid note type '{args.type}'. Must be thought, decision, bug, or task.")

    links: List[str] = args.link or []
    if node_type in ("thought", "decision") and not links:
        raise BrainValidationError(f"Each '{node_type}' node must have at least one --link target.")

    existing_nodes = storage.read_nodes()
    now_str = iso_now()
    ts_digits = datetime.datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    slug = make_slug(args.title)
    base_id = f"{node_type}:{ts_digits}-{slug}"
    node_id = base_id
    collision_idx = 2
    while node_id in existing_nodes:
        node_id = f"{base_id}-{collision_idx}"
        collision_idx += 1

    summary_text = (args.summary or "").strip()
    if len(summary_text) > MAX_SUMMARY_LENGTH:
        summary_text = summary_text[:MAX_SUMMARY_LENGTH]
    tags = _parse_tags_arg(getattr(args, "tags", None))

    nodes_to_write: List[Node] = []
    edges_to_create: List[Edge] = []
    superseded_nodes: List[str] = []

    for raw_l in links:
        raw_target, edge_type = _parse_link_argument(raw_l)
        if edge_type == "supersedes":
            existing = existing_nodes.get(raw_target)
            if existing is None:
                raise BrainValidationError(f"Cannot supersede unknown node `{raw_target}`.")
            target_id = raw_target
            if target_id not in superseded_nodes:
                superseded_nodes.append(target_id)
                sup_node = dataclasses.replace(
                    existing,
                    status="superseded",
                    updated=now_str,
                    session_id=GLOBAL_SESSION_ID,
                )
                existing_nodes[target_id] = sup_node
                nodes_to_write.append(sup_node)
        else:
            target_id = _normalize_link_target(
                raw_target, edge_type, existing_nodes, root, now_str, nodes_to_write
            )
        edges_to_create.append(
            Edge(src=node_id, dst=target_id, type=edge_type, weight=1.0, created=now_str)
        )

    node = Node(
        id=node_id,
        type=node_type,
        title=args.title.strip(),
        summary=summary_text,
        tags=tags,
        status="active",
        needs_summary=False,
        created=now_str,
        updated=now_str,
        session_id=GLOBAL_SESSION_ID,
        summary_source="manual",
    )
    nodes_to_write.append(node)

    storage.append_nodes(nodes_to_write)
    storage.append_edges(edges_to_create)

    res = {
        "created_edges": [e.to_dict() for e in edges_to_create],
        "node": node.to_dict(),
        "status": "ok",
        "superseded_nodes": superseded_nodes,
    }

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Created node `{node.id}`: {node.title}")
        for e in edges_to_create:
            print(f"  -> linked to `{e.dst}` via '{e.type}'")
        for superseded_id in superseded_nodes:
            print(f"  Superseded node: `{superseded_id}`")

    return 0


def cmd_touch(args: argparse.Namespace) -> int:
    """
    CLI: touch <path> --summary '...' [--link ...] [--tags ...] [--deleted]
    Update file node summary/sha1/symbols/imports, or mark deleted files superseded.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    config = storage.load_config()

    rel_path, full_path = _resolve_file_path_arg(args.path, root)
    node_id = f"file:{rel_path}"
    now_str = iso_now()
    mark_deleted = bool(getattr(args, "deleted", False)) or (not full_path.is_file())

    nodes = storage.read_nodes()
    edges = storage.read_edges()
    old_imports = _build_old_imports_map(edges).get(node_id, set())
    existing = nodes.get(node_id)

    summary_text = (args.summary or "").strip()
    if len(summary_text) > MAX_SUMMARY_LENGTH:
        summary_text = summary_text[:MAX_SUMMARY_LENGTH]
    new_tags = _parse_tags_arg(getattr(args, "tags", None))

    nodes_to_write: List[Node] = []
    edges_to_write: List[Edge] = []

    if mark_deleted:
        if existing is None:
            raise BrainValidationError(f"Cannot touch missing untracked file '{rel_path}'.")
        node = dataclasses.replace(
            existing,
            summary=summary_text or existing.summary,
            sha1=None,
            status="superseded",
            needs_summary=False,
            updated=now_str,
            session_id=GLOBAL_SESSION_ID,
            summary_source="manual" if summary_text else existing.summary_source,
        )
        nodes_to_write.append(node)
        edges_to_write.extend(_reconcile_file_imports(node_id, [], old_imports, now_str))
    else:
        raw_bytes, text, tree = _read_source_and_parse(full_path)
        current_sha1 = hashlib.sha1(raw_bytes).hexdigest() if raw_bytes is not None else compute_file_sha1(full_path)
        symbols = extract_file_symbols(full_path, text=text, tree=tree) if text is not None else (existing.symbols if existing else [])
        imported_ids = extract_file_imports(full_path, root, config, text=text, tree=tree)
        edges_to_write.extend(_reconcile_file_imports(node_id, imported_ids, old_imports, now_str))

        merged_tags = list(existing.tags) if existing else []
        for t in new_tags:
            if t not in merged_tags:
                merged_tags.append(t)

        node = Node(
            id=node_id,
            type="file",
            title=(existing.title if existing else "") or full_path.name,
            summary=summary_text,
            path=rel_path,
            sha1=current_sha1,
            tags=merged_tags,
            status="active",
            needs_summary=False,
            created=existing.created if existing else now_str,
            updated=now_str,
            session_id=GLOBAL_SESSION_ID,
            symbols=symbols,
            summary_source="manual",
        )
        nodes_to_write.append(node)
        nodes[node_id] = node

    created_manual_edges: List[Edge] = []
    for raw_l in (args.link or []):
        raw_target, edge_type = _parse_link_argument(raw_l)
        target_id = _normalize_link_target(raw_target, edge_type, nodes, root, now_str, nodes_to_write)
        edge = Edge(src=node_id, dst=target_id, type=edge_type, weight=1.0, created=now_str)
        created_manual_edges.append(edge)
        edges_to_write.append(edge)

    storage.append_nodes(nodes_to_write)
    storage.append_edges(edges_to_write)

    res = {
        "created_edges": [e.to_dict() for e in created_manual_edges],
        "node": node.to_dict(),
        "status": "ok",
    }

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Updated node `{node.id}` (status={node.status}).")
        for e in created_manual_edges:
            print(f"  -> linked to `{e.dst}` via '{e.type}'")

    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    """
    CLI: resolve <node_id> [--status done|superseded|active] [--summary '...']
    Cleanly resolve task, bug, decision, or other nodes without editing JSONL.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    nodes = storage.read_nodes()

    target_id = args.node_id.strip()
    if target_id not in nodes:
        rel, _ = _resolve_file_path_arg(target_id, root)
        if f"file:{rel}" in nodes:
            target_id = f"file:{rel}"
        else:
            raise BrainValidationError(f"Node '{args.node_id}' does not exist in graph.")

    new_status = (getattr(args, "status", None) or "done").lower()
    if new_status not in VALID_NODE_STATUSES:
        raise BrainValidationError(f"Invalid status '{new_status}'. Must be one of: {sorted(VALID_NODE_STATUSES)}")

    existing = nodes[target_id]
    prev_status = existing.status
    new_summary = (getattr(args, "summary", None) or "").strip()
    if len(new_summary) > MAX_SUMMARY_LENGTH:
        new_summary = new_summary[:MAX_SUMMARY_LENGTH]

    updated = dataclasses.replace(
        existing,
        status=new_status,
        summary=new_summary or existing.summary,
        summary_source="manual" if new_summary else existing.summary_source,
        needs_summary=False,
        updated=iso_now(),
        session_id=GLOBAL_SESSION_ID,
    )
    storage.append_node(updated)

    res = {
        "node": updated.to_dict(),
        "previous_status": prev_status,
        "status": "ok",
    }
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Resolved `{updated.id}`: {prev_status} -> {new_status}")
    return 0


def cmd_link(args: argparse.Namespace) -> int:
    """CLI: link <src> <dst> --type <edge_type> [--note '...'] [--weight 0.5]"""
    root = find_project_root(args.root)
    storage = BrainStorage(root)

    nodes = storage.read_nodes()
    if args.src not in nodes:
        raise BrainValidationError(f"Source node '{args.src}' does not exist in graph.")
    if args.dst not in nodes:
        raise BrainValidationError(f"Destination node '{args.dst}' does not exist in graph.")

    edge_type = args.type.lower()
    if edge_type not in VALID_EDGE_TYPES:
        raise BrainValidationError(f"Invalid edge type '{args.type}'. Must be one of: {sorted(VALID_EDGE_TYPES)}")

    weight = float(args.weight if args.weight is not None else 1.0)
    edge = Edge(
        src=args.src,
        dst=args.dst,
        type=edge_type,
        weight=weight,
        note=args.note or "",
        created=iso_now(),
    )
    storage.append_edge(edge)

    res = {"edge": edge.to_dict(), "status": "ok"}
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Linked `{edge.src}` -> `{edge.dst}` [{edge.type}] (weight={edge.weight})")
    return 0


def cmd_unlink(args: argparse.Namespace) -> int:
    """CLI: unlink <src> <dst> [--type <edge_type>]"""
    root = find_project_root(args.root)
    storage = BrainStorage(root)

    edge_type = args.type.lower() if args.type else None
    if edge_type and edge_type not in VALID_EDGE_TYPES:
        raise BrainValidationError(f"Invalid edge type '{args.type}'. Must be one of: {sorted(VALID_EDGE_TYPES)}")

    edges = storage.read_edges()
    matching_edges = [
        e for e in edges
        if e.src == args.src and e.dst == args.dst and (edge_type is None or e.type == edge_type)
    ]

    deletion_records: List[Edge] = []
    now_str = iso_now()

    if matching_edges:
        for m in matching_edges:
            deletion_records.append(Edge(
                src=m.src, dst=m.dst, type=m.type, weight=0.0, created=now_str, deleted=True
            ))
    else:
        deletion_records.append(Edge(
            src=args.src, dst=args.dst, type=edge_type or "relates_to", weight=0.0, created=now_str, deleted=True
        ))

    storage.append_edges(deletion_records)
    res = {"deleted_edges": [e.to_dict() for e in deletion_records], "status": "ok"}
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        for d in deletion_records:
            print(f"Unlinked `{d.src}` -x-> `{d.dst}` [{d.type}]")
    return 0


def cmd_batch(args: argparse.Namespace) -> int:
    """
    CLI: batch [--input <file> | --file <file> | -f <file>]
    Execute a JSON list (or JSONL stream) of touch, note, link, unlink, resolve
    operations atomically in a single read/write cycle.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    config = storage.load_config()

    input_file = getattr(args, "input_file", None)
    if input_file:
        p = Path(input_file)
        if not p.is_file():
            raise BrainValidationError(f"Batch input file does not exist: {input_file}")
        raw_text = p.read_text(encoding="utf-8")
    else:
        raw_text = sys.stdin.read()

    stripped = raw_text.strip()
    if not stripped:
        ops: List[Dict[str, Any]] = []
    elif stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as err:
            raise BrainValidationError(f"Invalid batch JSON array: {err}") from err
        if not isinstance(parsed, list):
            raise BrainValidationError("Batch JSON payload must be a list of operation objects.")
        ops = parsed
    else:
        ops = []
        for idx, line in enumerate(stripped.splitlines(), start=1):
            ln = line.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln)
            except json.JSONDecodeError as err:
                raise BrainValidationError(f"Invalid batch JSONL at line {idx}: {err}") from err
            if not isinstance(obj, dict):
                raise BrainValidationError(f"Batch JSONL line {idx} must be a JSON object.")
            ops.append(obj)

    nodes = storage.read_nodes()
    edges = storage.read_edges()
    old_imports_by_src = _build_old_imports_map(edges)
    active_edge_keys: Dict[Tuple[str, str, str], Edge] = {e.key: e for e in edges}

    now_str = iso_now()
    ts_digits = datetime.datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    nodes_to_write: List[Node] = []
    edges_to_write: List[Edge] = []
    op_results: List[Dict[str, Any]] = []

    for idx, item in enumerate(ops):
        if not isinstance(item, dict):
            raise BrainValidationError(f"Batch item #{idx} must be an object.")
        op = str(item.get("op") or item.get("cmd") or "").lower().strip()

        if op == "touch":
            raw_path = str(item.get("path") or "").strip()
            if not raw_path:
                raise BrainValidationError(f"Batch touch #{idx} missing 'path'.")
            rel_path, full_path = _resolve_file_path_arg(raw_path, root)
            node_id = f"file:{rel_path}"
            existing = nodes.get(node_id)
            summary_text = str(item.get("summary") or "").strip()[:MAX_SUMMARY_LENGTH]
            mark_deleted = bool(item.get("deleted", False)) or (not full_path.is_file())
            tags = _parse_tags_arg(item.get("tags"))

            if mark_deleted:
                if existing is None:
                    raise BrainValidationError(f"Batch touch #{idx}: missing untracked file '{rel_path}'.")
                node = dataclasses.replace(
                    existing,
                    summary=summary_text or existing.summary,
                    sha1=None,
                    status="superseded",
                    needs_summary=False,
                    updated=now_str,
                    session_id=GLOBAL_SESSION_ID,
                )
                diff_edges = _reconcile_file_imports(node_id, [], old_imports_by_src.get(node_id, set()), now_str)
                old_imports_by_src[node_id] = set()
            else:
                raw_bytes, text, tree = _read_source_and_parse(full_path)
                sha1 = hashlib.sha1(raw_bytes).hexdigest() if raw_bytes is not None else compute_file_sha1(full_path)
                syms = extract_file_symbols(full_path, text=text, tree=tree) if text is not None else (existing.symbols if existing else [])
                imps = extract_file_imports(full_path, root, config, text=text, tree=tree)
                diff_edges = _reconcile_file_imports(node_id, imps, old_imports_by_src.get(node_id, set()), now_str)
                old_imports_by_src[node_id] = set(imps)
                merged_tags = list(existing.tags) if existing else []
                for t in tags:
                    if t not in merged_tags:
                        merged_tags.append(t)
                node = Node(
                    id=node_id,
                    type="file",
                    title=(existing.title if existing else "") or full_path.name,
                    summary=summary_text,
                    path=rel_path,
                    sha1=sha1,
                    tags=merged_tags,
                    status="active",
                    needs_summary=False,
                    created=existing.created if existing else now_str,
                    updated=now_str,
                    session_id=GLOBAL_SESSION_ID,
                    symbols=syms,
                    summary_source="manual",
                )

            nodes[node_id] = node
            nodes_to_write.append(node)
            edges_to_write.extend(diff_edges)

            raw_links = item.get("link") if item.get("link") is not None else item.get("links")
            link_list = [raw_links] if isinstance(raw_links, str) else list(raw_links or [])
            for raw_l in link_list:
                raw_t, etype = _parse_link_argument(str(raw_l))
                tgt = _normalize_link_target(raw_t, etype, nodes, root, now_str, nodes_to_write)
                edges_to_write.append(Edge(src=node_id, dst=tgt, type=etype, weight=1.0, created=now_str))
            op_results.append({"op": "touch", "id": node_id, "status": node.status})

        elif op == "note":
            ntype = str(item.get("type") or "").lower().strip()
            if ntype not in ("thought", "decision", "bug", "task"):
                raise BrainValidationError(f"Batch note #{idx} invalid type '{ntype}'.")
            title = str(item.get("title") or "").strip()
            if not title:
                raise BrainValidationError(f"Batch note #{idx} missing 'title'.")
            summary_text = str(item.get("summary") or "").strip()[:MAX_SUMMARY_LENGTH]
            raw_links = item.get("link") if item.get("link") is not None else item.get("links")
            link_list = [raw_links] if isinstance(raw_links, str) else list(raw_links or [])
            if ntype in ("thought", "decision") and not link_list:
                raise BrainValidationError(f"Batch note #{idx} ({ntype}) requires at least one link.")

            base_id = f"{ntype}:{ts_digits}-{make_slug(title)}"
            node_id = base_id
            col = 2
            while node_id in nodes:
                node_id = f"{base_id}-{col}"
                col += 1

            for raw_l in link_list:
                raw_t, etype = _parse_link_argument(str(raw_l))
                if etype == "supersedes":
                    old_n = nodes.get(raw_t)
                    if old_n is None:
                        raise BrainValidationError(f"Batch note #{idx} cannot supersede unknown node '{raw_t}'.")
                    sup = dataclasses.replace(old_n, status="superseded", updated=now_str, session_id=GLOBAL_SESSION_ID)
                    nodes[raw_t] = sup
                    nodes_to_write.append(sup)
                    tgt = raw_t
                else:
                    tgt = _normalize_link_target(raw_t, etype, nodes, root, now_str, nodes_to_write)
                edges_to_write.append(Edge(src=node_id, dst=tgt, type=etype, weight=1.0, created=now_str))

            note_node = Node(
                id=node_id,
                type=ntype,
                title=title,
                summary=summary_text,
                tags=_parse_tags_arg(item.get("tags")),
                status="active",
                needs_summary=False,
                created=now_str,
                updated=now_str,
                session_id=GLOBAL_SESSION_ID,
                summary_source="manual",
            )
            nodes[node_id] = note_node
            nodes_to_write.append(note_node)
            op_results.append({"op": "note", "id": node_id, "type": ntype})

        elif op == "link":
            src = str(item.get("src") or "").strip()
            dst = str(item.get("dst") or "").strip()
            etype = str(item.get("type") or "relates_to").lower().strip()
            if src not in nodes:
                rel_s, _ = _resolve_file_path_arg(src, root)
                if f"file:{rel_s}" in nodes:
                    src = f"file:{rel_s}"
                else:
                    raise BrainValidationError(f"Batch link #{idx}: source '{src}' not found.")
            if dst not in nodes:
                dst = _normalize_link_target(dst, etype, nodes, root, now_str, nodes_to_write)
            if etype not in VALID_EDGE_TYPES:
                raise BrainValidationError(f"Batch link #{idx}: invalid edge type '{etype}'.")
            e = Edge(
                src=src,
                dst=dst,
                type=etype,
                weight=float(item.get("weight", 1.0)),
                note=str(item.get("note") or ""),
                created=now_str,
            )
            edges_to_write.append(e)
            active_edge_keys[e.key] = e
            op_results.append({"op": "link", "src": src, "dst": dst, "type": etype})

        elif op == "unlink":
            src = str(item.get("src") or "").strip()
            dst = str(item.get("dst") or "").strip()
            etype = str(item.get("type")).lower().strip() if item.get("type") else None
            if etype and etype not in VALID_EDGE_TYPES:
                raise BrainValidationError(f"Batch unlink #{idx}: invalid edge type '{etype}'.")
            matched = [
                e for e in active_edge_keys.values()
                if e.src == src and e.dst == dst and (etype is None or e.type == etype)
            ]
            if matched:
                for m in matched:
                    edges_to_write.append(Edge(src=m.src, dst=m.dst, type=m.type, weight=0.0, created=now_str, deleted=True))
                    active_edge_keys.pop(m.key, None)
            else:
                edges_to_write.append(Edge(src=src, dst=dst, type=etype or "relates_to", weight=0.0, created=now_str, deleted=True))
            op_results.append({"op": "unlink", "src": src, "dst": dst, "type": etype or "*"})

        elif op == "resolve":
            tid = str(item.get("id") or item.get("node_id") or item.get("path") or "").strip()
            if tid not in nodes:
                rel_t, _ = _resolve_file_path_arg(tid, root)
                if f"file:{rel_t}" in nodes:
                    tid = f"file:{rel_t}"
                else:
                    raise BrainValidationError(f"Batch resolve #{idx}: node '{tid}' not found.")
            new_st = str(item.get("status") or "done").lower().strip()
            if new_st not in VALID_NODE_STATUSES:
                raise BrainValidationError(f"Batch resolve #{idx}: invalid status '{new_st}'.")
            new_sum = str(item.get("summary") or "").strip()[:MAX_SUMMARY_LENGTH]
            existing = nodes[tid]
            upd = dataclasses.replace(
                existing,
                status=new_st,
                summary=new_sum or existing.summary,
                summary_source="manual" if new_sum else existing.summary_source,
                needs_summary=False,
                updated=now_str,
                session_id=GLOBAL_SESSION_ID,
            )
            nodes[tid] = upd
            nodes_to_write.append(upd)
            op_results.append({"op": "resolve", "id": tid, "status": new_st})

        else:
            raise BrainValidationError(
                f"Batch item #{idx} unsupported op '{op}'. Must be touch, note, link, unlink, or resolve."
            )

    storage.append_nodes(nodes_to_write)
    storage.append_edges(edges_to_write)

    res = {
        "applied": len(op_results),
        "edges_written": len(edges_to_write),
        "nodes_written": len(nodes_to_write),
        "results": op_results,
        "status": "ok",
    }
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Batch applied {len(op_results)} operation(s) ({len(nodes_to_write)} node(s), {len(edges_to_write)} edge(s)).")
    return 0


def cmd_compact(args: argparse.Namespace) -> int:
    """CLI: compact"""
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    stats = storage.compact()

    res = {
        "edges_compacted": stats["edges_before"] - stats["edges_after"],
        "nodes_compacted": stats["nodes_before"] - stats["nodes_after"],
        "stats": stats,
        "status": "ok",
    }

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print("Compaction complete:")
        print(f"  Nodes: {stats['nodes_before']} -> {stats['nodes_after']} ({res['nodes_compacted']} pruned)")
        print(f"  Edges: {stats['edges_before']} -> {stats['edges_after']} ({res['edges_compacted']} pruned)")

    return 0


def _pack_query_json_strict(
    query_str: str,
    engine: GraphQueryEngine,
    results: List[Tuple[Node, float, List[Edge]]],
    token_budget: Optional[int],
) -> Tuple[str, Dict[str, Any]]:
    """
    Serialize query results to JSON. When `token_budget` is set, strictly enforce
    `len(output) <= token_budget * 4` by using compact node/edge projections,
    prioritizing edges, and trimming results.
    """
    base_retrieval: Dict[str, Any] = {
        "depth": engine.last_depth,
        "token_budget": token_budget,
        "superseded_filtered": engine.last_superseded_filtered,
    }

    if not token_budget or token_budget <= 0:
        structured = []
        for node, score, connected in results:
            structured.append({
                "edges": [e.to_dict() for e in connected],
                "edges_omitted": engine.last_edges_omitted.get(node.id, 0),
                "node": node.to_dict(),
                "score": round(score, 2),
            })
        payload = {"query": query_str, "retrieval": base_retrieval, "results": structured}
        rendered = json.dumps(payload, indent=2)
        base_retrieval["estimated_tokens"] = round(len(rendered) / 4.0, 1)
        payload["retrieval"] = base_retrieval
        return json.dumps(payload, indent=2), payload

    budget_chars = max(80, int(token_budget * 4))
    trial_limit = max(80, budget_chars - 4)
    packed: List[Dict[str, Any]] = []
    truncated = False

    def _compact_node(nd: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "id": nd["id"],
            "type": nd["type"],
            "title": nd["title"],
            "status": nd["status"],
            "summary": nd["summary"],
        }
        if nd.get("path"):
            out["path"] = nd["path"]
        if nd.get("symbols"):
            out["symbols"] = nd["symbols"][:8]
        if nd.get("tags"):
            out["tags"] = nd["tags"]
        if nd.get("summary_source") == "auto":
            out["summary_source"] = "auto"
        return out

    def _compact_edge(ed: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "src": ed["src"],
            "dst": ed["dst"],
            "type": ed["type"],
            "weight": ed["weight"],
        }
        if ed.get("note"):
            out["note"] = ed["note"]
        return out

    def _serialize(items: List[Dict[str, Any]], est_tok: float, is_trunc: bool) -> str:
        ret = dict(base_retrieval)
        ret["estimated_tokens"] = est_tok
        ret["truncated"] = is_trunc
        return json.dumps({"query": query_str, "retrieval": ret, "results": items}, separators=(",", ":"))

    for idx, (node, score, connected) in enumerate(results):
        node_reasons = engine.last_match_reasons.get(node.id, [])
        node_dict = _compact_node(node.to_dict())
        omitted_engine = engine.last_edges_omitted.get(node.id, 0)
        added = False

        # Try progressively smaller edge counts so max useful results fit inside budget_chars
        for max_e in (3, 2, 1, 0):
            cand_edges = connected[:max_e]
            cand_omitted = omitted_engine + max(0, len(connected) - len(cand_edges))
            entry: Dict[str, Any] = {
                "edges": [_compact_edge(e.to_dict()) for e in cand_edges],
                "node": node_dict,
                "score": round(score, 2),
            }
            if node_reasons:
                entry["match_reasons"] = node_reasons
            if cand_omitted > 0:
                entry["edges_omitted"] = cand_omitted

            test_list = packed + [entry]
            trial = _serialize(test_list, 9999.9, idx < len(results) - 1 or cand_omitted > 0)
            if len(trial) <= trial_limit:
                packed.append(entry)
                if cand_omitted > 0:
                    truncated = True
                added = True
                break

        if not added:
            if not packed:
                slim_node = dict(node_dict)
                slim_node["symbols"] = slim_node.get("symbols", [])[:4]
                entry = {"edges": [], "node": slim_node, "score": round(score, 2)}
                if connected or omitted_engine:
                    entry["edges_omitted"] = len(connected) + omitted_engine
                trial = _serialize([entry], 9999.9, True)
                if len(trial) > trial_limit:
                    excess = len(trial) - trial_limit + 12
                    slim_node["summary"] = slim_node["summary"][:max(0, len(slim_node["summary"]) - excess)]
                    slim_node.pop("symbols", None)
                packed.append(entry)
            truncated = True
            break

    draft = _serialize(packed, 9999.9, truncated)
    final_tokens = round(len(draft) / 4.0, 1)
    final_json = _serialize(packed, final_tokens, truncated)
    return final_json, json.loads(final_json)


def _freshness_tag(node: Node) -> str:
    """Return a concise freshness/provenance label for plain-text output."""
    if node.status == "stale":
        return "stale"
    if node.status != "active":
        return node.status
    if node.needs_summary:
        return "needs_sum"
    return node.summary_source or "manual"


def _render_query_text_strict(
    query_str: str,
    engine: GraphQueryEngine,
    results: List[Tuple[Node, float, List[Edge]]],
    token_budget: Optional[int],
) -> str:
    """Render ultra-compact plain-text query output strictly obeying token_budget."""
    if not results:
        return f"No nodes found matching query '{query_str}'."

    budget_label = f", budget={token_budget}t" if token_budget and token_budget > 0 else ""
    header = f"# Query: '{query_str}' ({len(results)} hits, d={engine.last_depth}{budget_label})"
    out_parts: List[str] = [header]
    budget_chars = int(token_budget * 4) if token_budget and token_budget > 0 else 0
    cur_len = len(header)

    for idx, (node, score, connected) in enumerate(results):
        omitted_engine = engine.last_edges_omitted.get(node.id, 0)
        fresh = _freshness_tag(node)
        reasons = engine.last_match_reasons.get(node.id, [])
        why_part = f", {'+'.join(reasons[:3])}" if reasons else ""
        id_tail = node.id.split(":", 1)[-1].rsplit("/", 1)[-1]
        title_part = f"{node.title} — " if node.title and node.title != id_tail else ""
        sum_text = node.summary if idx < 5 else node.summary[:120]
        sym_list = node.symbols[:4] if (node.symbols and idx < 4) else []

        def _fmt_block(edge_limit: int, include_syms: bool = True) -> str:
            head = f"[{score:.1f}] `{node.id}` ({node.type}, {fresh}{why_part}): {title_part}{sum_text}".rstrip()
            meta_parts: List[str] = []
            if include_syms and sym_list:
                meta_parts.append(f"syms:{','.join(sym_list)}")
            if connected and edge_limit > 0:
                link_strs = []
                for e in connected[:edge_limit]:
                    arrow = "->" if e.src == node.id else "<-"
                    other = e.dst if e.src == node.id else e.src
                    link_strs.append(f"{arrow}{e.type}:{other}")
                extra_links = omitted_engine + max(0, len(connected) - edge_limit)
                if extra_links > 0:
                    link_strs.append(f"+{extra_links}")
                meta_parts.append("links:" + ", ".join(link_strs))
            if meta_parts:
                return head + "\n  " + " | ".join(meta_parts)
            return head

        if not budget_chars:
            out_parts.append(_fmt_block(3 if idx < 5 else 2, True))
            continue

        placed = False
        default_edges = 3 if idx < 5 else 2
        for e_lim, inc_sym in ((default_edges, True), (2, True), (0, True), (0, False)):
            blk = _fmt_block(e_lim, inc_sym)
            if cur_len + 1 + len(blk) <= budget_chars:
                out_parts.append(blk)
                cur_len += 1 + len(blk)
                placed = True
                break
        if not placed:
            if idx == 0:
                avail = max(20, budget_chars - cur_len - 1)
                short_blk = f"[{score:.1f}] `{node.id}` ({node.type},{fresh}): {sum_text}"
                out_parts.append(short_blk[:avail])
            break

    return "\n".join(out_parts)


def cmd_query(args: argparse.Namespace) -> int:
    """CLI: query <keyword|id> [--depth N] [--budget N] [--type ...]"""
    root = find_project_root(args.root)
    storage = BrainStorage(root)

    nodes = storage.read_nodes()
    edges = storage.read_edges()

    engine = GraphQueryEngine(nodes, edges)
    token_budget = int(args.budget) if int(args.budget or 0) > 0 else None
    results = engine.query(
        keyword_or_id=args.query,
        max_depth=None if int(args.depth or 0) == 0 else int(args.depth),
        filter_type=args.type,
        top_k=15,
        token_budget=token_budget,
    )

    if args.json:
        rendered_json, _ = _pack_query_json_strict(args.query, engine, results, token_budget)
        print(rendered_json)
    else:
        print(_render_query_text_strict(args.query, engine, results, token_budget))

    return 0


def cmd_context(args: argparse.Namespace) -> int:
    """
    CLI: context <path_or_id> [--depth 2] [--budget 1500] (alias: impact)
    Show summary, symbols, upstream imports, downstream dependents/callers,
    covering tests, and governing decisions/bugs/tasks.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    nodes = storage.read_nodes()
    edges = storage.read_edges()

    raw_target = args.target.strip()
    nid: Optional[str] = None
    if raw_target in nodes:
        nid = raw_target
    else:
        rel, _ = _resolve_file_path_arg(raw_target, root)
        if f"file:{rel}" in nodes:
            nid = f"file:{rel}"
        else:
            low = raw_target.lower()
            matches = [
                k for k, n in nodes.items()
                if k.lower() == low or (n.path and n.path.lower() == low)
            ]
            if not matches:
                matches = [
                    k for k, n in nodes.items()
                    if n.status != "superseded" and (k.endswith("/" + raw_target) or (n.title.lower() == low))
                ]
            if len(matches) == 1:
                nid = matches[0]
            elif len(matches) > 1:
                nid = sorted(matches)[0]

    if not nid or nid not in nodes:
        raise BrainValidationError(f"Target node or path '{args.target}' not found in graph.")

    target_node = nodes[nid]
    depth = max(1, int(getattr(args, "depth", 2) or 2))
    budget = int(getattr(args, "budget", 1500) or 1500)
    budget_chars = max(200, budget * 4)

    out_imp: Dict[str, List[str]] = {}
    in_imp: Dict[str, List[str]] = {}
    incident: List[Edge] = []
    for e in edges:
        if e.deleted:
            continue
        src_n = nodes.get(e.src)
        dst_n = nodes.get(e.dst)
        if not src_n or not dst_n or src_n.status == "superseded" or dst_n.status == "superseded":
            continue
        if e.src == nid or e.dst == nid:
            incident.append(e)
        if e.type in ("imports", "depends_on"):
            out_imp.setdefault(e.src, []).append(e.dst)
            in_imp.setdefault(e.dst, []).append(e.src)

    def _bfs(adj_map: Dict[str, List[str]], max_d: int) -> List[str]:
        seen: Set[str] = {nid}
        ordered: List[str] = []
        q: deque[Tuple[str, int]] = deque([(nid, 0)])
        while q:
            curr, d = q.popleft()
            if d >= max_d:
                continue
            for nxt in sorted(adj_map.get(curr, [])):
                if nxt not in seen:
                    seen.add(nxt)
                    ordered.append(nxt)
                    q.append((nxt, d + 1))
        return ordered

    upstream_ids = _bfs(out_imp, depth)
    downstream_ids = _bfs(in_imp, depth)

    def _is_test_node(n: Node) -> bool:
        p = (n.path or n.id).lower()
        return n.type == "test" or "/tests/" in p or p.startswith("tests/") or "test_" in p or ".test." in p

    test_ids: List[str] = []
    test_seen: Set[str] = set()
    for e in incident:
        other_id = e.src if e.dst == nid else e.dst
        other_n = nodes.get(other_id)
        if other_n and other_n.status != "superseded" and (e.type == "tests" or _is_test_node(other_n)):
            if other_id not in test_seen:
                test_seen.add(other_id)
                test_ids.append(other_id)
    for did in downstream_ids:
        dn = nodes.get(did)
        if dn and _is_test_node(dn) and did not in test_seen:
            test_seen.add(did)
            test_ids.append(did)

    # Governing decisions, open bugs, open tasks within 1-hop (or connected to direct neighbors)
    scope_ids = {nid} | set(upstream_ids[:10]) | set(downstream_ids[:10])
    decisions: List[Dict[str, Any]] = []
    bugs: List[Dict[str, Any]] = []
    tasks: List[Dict[str, Any]] = []
    seen_gov: Set[str] = set()
    for e in edges:
        if e.deleted:
            continue
        for cand_id, anchor_id in ((e.src, e.dst), (e.dst, e.src)):
            if anchor_id in scope_ids and cand_id not in seen_gov:
                cn = nodes.get(cand_id)
                if not cn or cn.status == "superseded":
                    continue
                if cn.type == "decision":
                    seen_gov.add(cand_id)
                    decisions.append({"id": cn.id, "title": cn.title, "summary": cn.summary, "status": cn.status})
                elif cn.type == "bug" and cn.status == "active":
                    seen_gov.add(cand_id)
                    bugs.append({"id": cn.id, "title": cn.title, "summary": cn.summary, "status": cn.status})
                elif cn.type == "task" and cn.status == "active":
                    seen_gov.add(cand_id)
                    tasks.append({"id": cn.id, "title": cn.title, "summary": cn.summary, "status": cn.status})

    downstream_non_test = [d for d in downstream_ids if d not in test_seen]

    if args.json:
        payload: Dict[str, Any] = {
            "bugs": bugs[:10],
            "decisions": decisions[:10],
            "depth": depth,
            "downstream_dependents": downstream_non_test[:30],
            "node": target_node.to_dict(),
            "status": "ok",
            "tasks": tasks[:10],
            "tests": sorted(test_ids)[:20],
            "upstream_imports": upstream_ids[:30],
        }
        rendered = json.dumps(payload, separators=(",", ":"))
        while len(rendered) > budget_chars and (len(payload["downstream_dependents"]) > 5 or len(payload["upstream_imports"]) > 5):
            payload["downstream_dependents"] = payload["downstream_dependents"][:-5]
            payload["upstream_imports"] = payload["upstream_imports"][:-5]
            rendered = json.dumps(payload, separators=(",", ":"))
        print(rendered)
    else:
        fresh = _freshness_tag(target_node)
        lines = [
            f"`{target_node.id}` ({target_node.type}/{target_node.status}, {fresh}): {target_node.summary or '(none)'}",
        ]
        if target_node.symbols:
            lines.append(f"Syms: {', '.join(target_node.symbols[:15])}")
        if upstream_ids:
            extra = f" (+{len(upstream_ids) - 12})" if len(upstream_ids) > 12 else ""
            lines.append(f"Up({len(upstream_ids)}): {', '.join(upstream_ids[:12])}{extra}")
        if downstream_non_test:
            extra = f" (+{len(downstream_non_test) - 15})" if len(downstream_non_test) > 15 else ""
            lines.append(f"Down({len(downstream_non_test)}): {', '.join(downstream_non_test[:15])}{extra}")
        if test_ids:
            sorted_tests = sorted(test_ids)
            extra = f" (+{len(sorted_tests) - 10})" if len(sorted_tests) > 10 else ""
            lines.append(f"Tests({len(sorted_tests)}): {', '.join(sorted_tests[:10])}{extra}")
        if decisions:
            lines.append("Decisions:")
            for d in decisions[:5]:
                lines.append(f"  - `{d['id']}` {d['title']}: {d['summary'][:110]}")
        if bugs:
            lines.append("Open Bugs:")
            for b in bugs[:5]:
                lines.append(f"  - [!] `{b['id']}` {b['title']}: {b['summary'][:110]}")
        if tasks:
            lines.append("Open Tasks:")
            for t in tasks[:5]:
                lines.append(f"  - [ ] `{t['id']}` {t['title']}: {t['summary'][:110]}")

        out_text = "\n".join(lines)
        if len(out_text) > budget_chars:
            out_text = out_text[:budget_chars - 14] + "\n...(truncated)"
        print(out_text)

    return 0


def cmd_digest(args: argparse.Namespace) -> int:
    """CLI: digest — Generate .brain/INDEX.md strictly <= 8000 characters."""
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    storage.ensure_brain_dir()
    config = storage.load_config()

    nodes = storage.read_nodes()
    edges = storage.read_edges()

    digest_md = generate_index_content(root, config, nodes, edges)
    atomic_write_text(storage.index_path, digest_md)

    res = {
        "character_count": len(digest_md),
        "index_path": storage.index_path.as_posix(),
        "status": "ok",
    }

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Generated {storage.index_path} ({len(digest_md)} chars, <= {MAX_INDEX_CHARACTERS} max).")

    return 0


def cmd_wake(args: argparse.Namespace) -> int:
    """
    CLI: wake [query] [--budget 1800] (alias: brief)
    Single-call session startup: stat-sync + refresh INDEX.md + emit compact brief
    (and optional task query subgraph) strictly inside `--budget`.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    storage.ensure_brain_dir()
    config = storage.load_config()

    sync_res = _run_sync_internal(root, storage, config)
    nodes = storage.read_nodes()
    edges = storage.read_edges()

    # Refresh INDEX.md if missing or if sync changed anything
    changed_any = bool(sync_res["stale"] or sync_res["new"] or sync_res["deleted"])
    if changed_any or not storage.index_path.is_file():
        digest_md = generate_index_content(root, config, nodes, edges)
        atomic_write_text(storage.index_path, digest_md)
    else:
        digest_md = storage.index_path.read_text(encoding="utf-8")

    budget = max(200, int(getattr(args, "budget", 1800) or 1800))
    budget_chars = budget * 4
    query_str = (getattr(args, "query", None) or "").strip()

    decisions = sorted(
        [n for n in nodes.values() if n.type == "decision" and n.status != "superseded"],
        key=lambda n: n.created,
        reverse=True,
    )
    bugs = sorted(
        [n for n in nodes.values() if n.type == "bug" and n.status == "active"],
        key=lambda n: n.created,
        reverse=True,
    )
    tasks = sorted(
        [n for n in nodes.values() if n.type == "task" and n.status == "active"],
        key=lambda n: n.created,
        reverse=True,
    )

    q_results: List[Tuple[Node, float, List[Edge]]] = []
    engine: Optional[GraphQueryEngine] = None
    if query_str:
        engine = GraphQueryEngine(nodes, edges)
        q_results = engine.query(
            query_str,
            max_depth=None if int(getattr(args, "depth", 0) or 0) == 0 else int(args.depth),
            top_k=12,
            token_budget=max(200, budget // 2),
        )

    if args.json:
        payload: Dict[str, Any] = {
            "decisions": [{"id": d.id, "title": d.title, "summary": d.summary} for d in decisions[:5]],
            "digest_chars": len(digest_md),
            "index_path": storage.index_path.as_posix(),
            "open_bugs": [{"id": b.id, "title": b.title, "summary": b.summary} for b in bugs[:5]],
            "open_tasks": [{"id": t.id, "title": t.title, "summary": t.summary} for t in tasks[:5]],
            "status": "ok",
            "sync": sync_res,
        }
        if query_str and engine is not None:
            payload["query"] = query_str
            payload["results"] = [
                {
                    "edges": [e.to_dict() for e in conn[:3]],
                    "match_reasons": engine.last_match_reasons.get(n.id, []),
                    "node": n.to_dict(),
                    "score": round(sc, 2),
                }
                for n, sc, conn in q_results
            ]
        rendered = json.dumps(payload, separators=(",", ":"))
        while len(rendered) > budget_chars and payload.get("results"):
            payload["results"].pop()
            rendered = json.dumps(payload, separators=(",", ":"))
        payload["estimated_tokens"] = round(len(rendered) / 4.0, 1)
        print(json.dumps(payload, separators=(",", ":")))
        return 0

    # Plain-text ultra-compact briefing keeping "# Project Brain Index" heading
    lines: List[str] = [
        "# Project Brain Index",
        f"Sync: stale={len(sync_res['stale'])} new={len(sync_res['new'])} del={len(sync_res['deleted'])}",
    ]
    for label, key, limit in (("Stale", "stale", 10), ("New", "new", 10), ("Del", "deleted", 8)):
        vals = sync_res[key]
        if vals:
            extra = f" (+{len(vals) - limit})" if len(vals) > limit else ""
            lines.append(f"{label}: {', '.join(vals[:limit])}{extra}")

    desc = config.description or infer_project_description(root)
    lines.append(f"Desc: {desc[:180]}")

    mods = detect_main_modules(root, nodes)
    if mods:
        lines.append("Mods: " + ", ".join(f"{m}/({c})" for m, c in mods))

    if decisions:
        lines.append("Decisions:")
        for d in decisions[:5]:
            lines.append(f"  - `{d.id}` {d.title}: {d.summary[:100]}")
    if bugs:
        lines.append("Open Bugs:")
        for b in bugs[:5]:
            lines.append(f"  - [!] `{b.id}` {b.title}: {b.summary[:100]}")
    if tasks:
        lines.append("Open Tasks:")
        for t in tasks[:5]:
            lines.append(f"  - [ ] `{t.id}` {t.title}: {t.summary[:100]}")

    base_text = "\n".join(lines)
    if query_str and engine is not None and len(base_text) < budget_chars - 120:
        rem_tokens = max(50, (budget_chars - len(base_text) - 8) // 4)
        q_text = _render_query_text_strict(query_str, engine, q_results, rem_tokens)
        full_out = base_text + "\n" + q_text
    else:
        full_out = base_text

    if len(full_out) > budget_chars:
        full_out = full_out[:budget_chars - 14] + "\n...(truncated)"
    print(full_out)
    return 0


NON_CODE_ORPHAN_EXEMPT_EXTS: Set[str] = {
    ".md", ".txt", ".rst", ".json", ".yaml", ".yml", ".toml", ".ini",
    ".cfg", ".conf", ".env", ".csv", ".sql", ".css", ".scss", ".less",
    ".svg", ".xml", ".lock",
}


def _is_exempt_orphan_node(node: Node) -> bool:
    """Return True if a file node is standalone doc/config/dotfile exempt from orphan_node."""
    if node.type != "file":
        return False
    rel = (node.path or "").replace("\\", "/")
    if not rel and node.id.startswith("file:"):
        rel = node.id[5:]
    if not rel:
        return False
    if rel in INSTRUCTION_DOC_PATHS:
        return True
    basename = Path(rel).name
    if basename.startswith("."):
        return True
    base_low = basename.lower()
    if base_low in {"license", "makefile", "dockerfile"} or base_low.startswith(("license.", "dockerfile.")):
        return True
    return Path(basename).suffix.lower() in NON_CODE_ORPHAN_EXEMPT_EXTS


def cmd_lint(args: argparse.Namespace) -> int:
    """
    CLI: lint [--fix] [--verbose]
    Check (and optionally auto-repair with --fix) orphans, dangling edges,
    empty summaries, duplicate JSONL records, and stale locks.
    """
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    config = storage.load_config()
    do_fix = bool(getattr(args, "fix", False))
    verbose = bool(getattr(args, "verbose", False))

    fixed_summary: Dict[str, int] = {
        "compacted_records": 0,
        "pruned_dangling_edges": 0,
        "superseded_missing_files": 0,
        "backfilled_summaries": 0,
    }

    if do_fix:
        nodes = storage.read_nodes()
        edges = storage.read_edges()
        now_str = iso_now()
        nodes_to_update: List[Node] = []
        edges_to_delete: List[Edge] = []

        # 1. Mark missing active file nodes superseded
        for nid, n in list(nodes.items()):
            if n.type == "file" and n.path and n.status != "superseded":
                if not (root / n.path).is_file():
                    upd = dataclasses.replace(
                        n, status="superseded", sha1=None, needs_summary=False,
                        updated=now_str, session_id=GLOBAL_SESSION_ID,
                    )
                    nodes[nid] = upd
                    nodes_to_update.append(upd)
                    fixed_summary["superseded_missing_files"] += 1

        # 2. Prune dangling edges (including edges referencing missing files)
        for e in edges:
            src_n = nodes.get(e.src)
            dst_n = nodes.get(e.dst)
            if src_n is None or dst_n is None:
                edges_to_delete.append(Edge(src=e.src, dst=e.dst, type=e.type, weight=0.0, created=now_str, deleted=True))
                fixed_summary["pruned_dangling_edges"] += 1

        # 3. Backfill clean auto-summaries on active nodes with empty summary
        for nid, n in list(nodes.items()):
            if n.status == "active" and not (n.summary or "").strip():
                if n.type == "file" and n.path and (root / n.path).is_file():
                    fp = root / n.path
                    raw_bytes, text, tree = _read_source_and_parse(fp)
                    syms = extract_file_symbols(fp, text=text, tree=tree) if text is not None else n.symbols
                    imps = extract_file_imports(fp, root, config, text=text, tree=tree) if text is not None else []
                    auto_sum = generate_file_summary(fp, symbols=syms, imports=imps, text=text, tree=tree)
                    upd = dataclasses.replace(
                        n, summary=auto_sum, summary_source="auto", symbols=syms,
                        updated=now_str, session_id=GLOBAL_SESSION_ID,
                    )
                else:
                    upd = dataclasses.replace(
                        n, summary=f"{n.type.title()}: {n.title}.", summary_source="auto",
                        updated=now_str, session_id=GLOBAL_SESSION_ID,
                    )
                nodes[nid] = upd
                nodes_to_update.append(upd)
                fixed_summary["backfilled_summaries"] += 1

        if nodes_to_update:
            storage.append_nodes(nodes_to_update)
        if edges_to_delete:
            storage.append_edges(edges_to_delete)

        comp_stats = storage.compact()
        fixed_summary["compacted_records"] = (
            (comp_stats["nodes_before"] - comp_stats["nodes_after"])
            + (comp_stats["edges_before"] - comp_stats["edges_after"])
        )

    nodes = storage.read_nodes()
    edges = storage.read_edges()
    issues: List[Dict[str, Any]] = []

    connected_ids: Set[str] = set()
    for e in edges:
        connected_ids.add(e.src)
        connected_ids.add(e.dst)

    for nid, node in nodes.items():
        if node.status == "active" and nid not in connected_ids and not _is_exempt_orphan_node(node):
            issues.append({
                "id": nid,
                "message": f"Active node `{nid}` has no connected edges.",
                "type": "orphan_node",
            })

    for e in edges:
        if e.src not in nodes:
            issues.append({
                "edge": e.to_dict(),
                "message": f"Edge points from non-existent source node: `{e.src}`",
                "type": "dangling_edge_src",
            })
        if e.dst not in nodes:
            issues.append({
                "edge": e.to_dict(),
                "message": f"Edge points to non-existent destination node: `{e.dst}`",
                "type": "dangling_edge_dst",
            })

    for nid, node in nodes.items():
        if node.status == "active" and not (node.summary or "").strip():
            issues.append({
                "id": nid,
                "message": f"Active node `{nid}` has an empty summary.",
                "type": "empty_summary",
            })

    if storage.nodes_path.exists():
        raw_ids: Set[str] = set()
        duplicates = 0
        try:
            with open(storage.nodes_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        rec = json.loads(line)
                        rid = rec.get("id")
                        if rid in raw_ids:
                            duplicates += 1
                        else:
                            raw_ids.add(rid)
            if duplicates > 0:
                issues.append({
                    "duplicates": duplicates,
                    "message": f"Found {duplicates} duplicate node records in nodes.jsonl. Run `brain compact`.",
                    "type": "uncompacted_nodes",
                })
        except Exception:
            pass

    now = time.time()
    for lp in (storage.nodes_lock_path, storage.edges_lock_path):
        if lp.exists():
            try:
                age = now - lp.stat().st_mtime
                if lock_owner_is_dead(lp):
                    issues.append({
                        "age_seconds": round(age, 1),
                        "message": f"Stale lock file detected: {lp} (recorded process is dead).",
                        "path": str(lp),
                        "type": "stale_lock",
                    })
                elif age > DEFAULT_STALE_LOCK_AGE:
                    text = lp.read_text(encoding="utf-8")
                    if text.strip() and "released=1" not in text and not re.search(r"^pid=(\d+)$", text, re.MULTILINE):
                        issues.append({
                            "age_seconds": round(age, 1),
                            "message": f"Stale lock file detected: {lp} ({age:.1f}s old).",
                            "path": str(lp),
                            "type": "stale_lock",
                        })
            except OSError as err:
                issues.append({
                    "message": f"Could not inspect lock file {lp}: {err}",
                    "path": str(lp),
                    "type": "lock_read_error",
                })

    clean = len(issues) == 0
    res: Dict[str, Any] = {"clean": clean, "issue_count": len(issues), "issues": issues}
    if do_fix:
        res["fixed"] = fixed_summary

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        if do_fix:
            print(
                f"Lint --fix: compacted={fixed_summary['compacted_records']}, "
                f"pruned_edges={fixed_summary['pruned_dangling_edges']}, "
                f"superseded_missing={fixed_summary['superseded_missing_files']}, "
                f"backfilled={fixed_summary['backfilled_summaries']}"
            )
        if clean:
            print("Lint: clean (0 issues).")
        else:
            print(f"Lint: {len(issues)} issue(s):")
            if verbose:
                for iss in issues:
                    print(f"  - [{iss['type']}] {iss['message']}")
            else:
                grouped: Dict[str, List[Dict[str, Any]]] = {}
                for iss in issues:
                    grouped.setdefault(iss["type"], []).append(iss)
                for itype, grp in grouped.items():
                    for iss in grp[:10]:
                        print(f"  - [{itype}] {iss['message']}")
                    if len(grp) > 10:
                        print(f"  ... and {len(grp) - 10} more (use --json or --verbose)")

    return 0 if clean else 1


def cmd_serve(args: argparse.Namespace) -> int:
    """CLI: serve [--port 8765] — Threaded HTTP server bound to 127.0.0.1 ONLY."""
    root = find_project_root(args.root)
    storage = BrainStorage(root)
    skill_dir = find_skill_dir()

    port = int(args.port or DEFAULT_PORT)
    server_address = ("127.0.0.1", port)

    BrainViewerHandler.storage = storage
    BrainViewerHandler.skill_dir = skill_dir
    BrainViewerHandler._graph_cache = None

    try:
        httpd = http.server.ThreadingHTTPServer(server_address, BrainViewerHandler)
    except OSError as err:
        sys.stderr.write(f"Failed to bind to 127.0.0.1:{port}: {err}\n")
        return 1

    url = f"http://127.0.0.1:{port}/"
    if args.json:
        print(json.dumps({"port": port, "status": "running", "url": url}))
    else:
        print(f"Project Brain viewer running at {url}")
        print("Press Ctrl+C to terminate.")

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        if not args.json:
            print("\nShutting down Project Brain viewer.")
    finally:
        httpd.server_close()

    return 0


# ============================================================================
# ARGUMENT PARSER SETUP & MAIN ENTRYPOINT
# ============================================================================

_OPTIONS_WITH_VALUE: Set[str] = {
    "--root", "--agent", "--type", "--title", "--summary", "--link",
    "--note", "--weight", "--depth", "--budget", "--port",
    "--input", "--file", "-f", "--status", "--tags",
}


def _normalize_argv(argv: List[str]) -> List[str]:
    """
    Move `--json` and `--root <val>` to the front while preserving values of
    options like `--summary` or `--title` that might contain `--json` or `--root`.
    """
    global_flags: List[str] = []
    rest: List[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--json":
            global_flags.append(arg)
            i += 1
        elif arg == "--root" and i + 1 < len(argv):
            global_flags.extend([arg, argv[i + 1]])
            i += 2
        elif arg.startswith("--root="):
            global_flags.append(arg)
            i += 1
        elif arg in _OPTIONS_WITH_VALUE and i + 1 < len(argv):
            rest.extend([arg, argv[i + 1]])
            i += 2
        else:
            rest.append(arg)
            i += 1
    return global_flags + rest


def build_cli_parser() -> argparse.ArgumentParser:
    """Configure the command-line interface arguments and subcommands."""
    parser = argparse.ArgumentParser(
        prog="brain",
        description="project-brain: Persistent Graph Memory for AI Coding Agents (v2.0)",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    parser.add_argument("--root", type=str, default=None, help="Explicit project root directory")
    parser.add_argument("--json", action="store_true", default=False, help="Output JSON for machine consumption")
    parser.add_argument("--version", action="version", version=f"project-brain {VERSION}")

    subparsers = parser.add_subparsers(dest="command", title="commands", description="Available brain commands")

    # init
    p_init = subparsers.add_parser("init", help="Initialize .brain/ and inject instructions into agent docs")
    p_init.add_argument("--dry-run", action="store_true", help="Preview initialization without writing files")
    p_init.add_argument("--no-instruction-injection", action="store_true", help="Initialize data without modifying agent instruction files")
    p_init.add_argument("--skip-bootstrap", action="store_true", help="Initialize only; do not automatically scan and generate INDEX.md")
    p_init.add_argument("--agent", choices=["all", "codex", "gemini", "copilot"], default="all", help="Limit instruction injection to one agent")

    # doctor
    subparsers.add_parser("doctor", help="Verify environment health, paths, writability, and locks")

    # scan
    subparsers.add_parser("scan", help="Scan project files, extract symbols, and diff import dependencies")

    # sync
    subparsers.add_parser("sync", help="Stat-cached check of filesystem changes; print stale and new files")

    # wake (alias brief)
    p_wake = subparsers.add_parser("wake", aliases=["brief"], help="Single-call session startup: sync + digest + compact briefing")
    p_wake.add_argument("query", nargs="?", default=None, help="Optional task query to include relevant subgraph context")
    p_wake.add_argument("--budget", type=int, default=1800, help="Maximum briefing budget in tokens")
    p_wake.add_argument("--depth", type=int, default=0, help="Graph traversal depth for optional query")

    # query
    p_query = subparsers.add_parser("query", help="Search graph nodes using hybrid BM25 + degree-damped graph proximity")
    p_query.add_argument("query", type=str, help="Search keywords or exact node ID")
    p_query.add_argument("--depth", type=int, default=0, help="Maximum graph depth; 0 adapts depth to match quality")
    p_query.add_argument("--budget", type=int, default=0, help="Maximum retrieval budget in tokens; 0 means unlimited")
    p_query.add_argument("--type", type=str, default=None, choices=sorted(VALID_NODE_TYPES), help="Filter by node type")

    # context (alias impact)
    p_ctx = subparsers.add_parser("context", aliases=["impact"], help="Inspect imports, dependents, tests, decisions, and bugs for a file or node")
    p_ctx.add_argument("target", type=str, help="File path or node ID")
    p_ctx.add_argument("--depth", type=int, default=2, help="Impact traversal depth")
    p_ctx.add_argument("--budget", type=int, default=1500, help="Maximum context budget in tokens")

    # note
    p_note = subparsers.add_parser("note", help="Record a thought, decision, bug, or task node with links")
    p_note.add_argument("--type", required=True, choices=["thought", "decision", "bug", "task"], help="Item type")
    p_note.add_argument("--title", required=True, type=str, help="Item title")
    p_note.add_argument("--summary", required=True, type=str, help="Short summary description (<= 280 chars)")
    p_note.add_argument("--link", action="append", default=[], help="Target node/path: <node_id|path> or <id>:<edge_type>")
    p_note.add_argument("--tags", action="append", default=[], help="Optional tags (comma-separated or repeated)")

    # touch
    p_touch = subparsers.add_parser("touch", help="Update/create a file node's summary/imports or mark deleted files superseded")
    p_touch.add_argument("path", type=str, help="Relative, absolute, or file:-prefixed path")
    p_touch.add_argument("--summary", required=True, type=str, help="1-2 sentence summary of file role (<= 280 chars)")
    p_touch.add_argument("--link", action="append", default=[], help="Target node/path: <node_id|path> or <id>:<edge_type>")
    p_touch.add_argument("--tags", action="append", default=[], help="Optional tags (comma-separated or repeated)")
    p_touch.add_argument("--deleted", action="store_true", help="Explicitly mark file as deleted (superseded)")

    # resolve
    p_resolve = subparsers.add_parser("resolve", help="Resolve a task, bug, or decision node to done/superseded/active")
    p_resolve.add_argument("node_id", type=str, help="Target node ID")
    p_resolve.add_argument("--status", default="done", choices=sorted(VALID_NODE_STATUSES), help="Target node status")
    p_resolve.add_argument("--summary", type=str, default=None, help="Optional resolution summary")

    # batch
    p_batch = subparsers.add_parser("batch", help="Execute multiple touch/note/link/unlink/resolve operations atomically")
    p_batch.add_argument("--input", "--file", "-f", dest="input_file", type=str, default=None, help="JSON/JSONL file path (reads stdin if omitted)")

    # link
    p_link = subparsers.add_parser("link", help="Create a directed relationship between two nodes")
    p_link.add_argument("src", type=str, help="Source node ID")
    p_link.add_argument("dst", type=str, help="Destination node ID")
    p_link.add_argument("--type", required=True, choices=sorted(VALID_EDGE_TYPES), help="Relationship edge type")
    p_link.add_argument("--note", type=str, default="", help="Optional context note")
    p_link.add_argument("--weight", type=float, default=1.0, help="Relationship weight in range [0.0, 1.0]")

    # unlink
    p_unlink = subparsers.add_parser("unlink", help="Remove a directed relationship between two nodes")
    p_unlink.add_argument("src", type=str, help="Source node ID")
    p_unlink.add_argument("dst", type=str, help="Destination node ID")
    p_unlink.add_argument("--type", choices=sorted(VALID_EDGE_TYPES), default=None, help="Optional edge type")

    # compact
    subparsers.add_parser("compact", help="Merge JSONL files, purge deleted edges, and deduplicate nodes")

    # digest
    subparsers.add_parser("digest", help="Generate .brain/INDEX.md digest summary (<= 2000 tokens)")

    # lint
    p_lint = subparsers.add_parser("lint", help="Verify graph integrity (orphans, dangling edges, empty summaries)")
    p_lint.add_argument("--fix", action="store_true", help="Auto-compact duplicates, prune dangling edges, and backfill auto-summaries")
    p_lint.add_argument("--verbose", action="store_true", help="Print all issues without capping at 10 per type")

    # serve
    p_serve = subparsers.add_parser("serve", help="Start local interactive browser viewer at http://127.0.0.1:8765")
    p_serve.add_argument("--port", type=int, default=DEFAULT_PORT, help="Local port to bind to")

    return parser


def main() -> int:
    """Main CLI entrypoint."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = build_cli_parser()
    args = parser.parse_args(_normalize_argv(sys.argv[1:]))

    if not args.command:
        parser.print_help()
        return 0

    command_handlers: Dict[str, Callable[[argparse.Namespace], int]] = {
        "batch": cmd_batch,
        "brief": cmd_wake,
        "compact": cmd_compact,
        "context": cmd_context,
        "digest": cmd_digest,
        "doctor": cmd_doctor,
        "impact": cmd_context,
        "init": cmd_init,
        "link": cmd_link,
        "lint": cmd_lint,
        "note": cmd_note,
        "query": cmd_query,
        "resolve": cmd_resolve,
        "scan": cmd_scan,
        "serve": cmd_serve,
        "sync": cmd_sync,
        "touch": cmd_touch,
        "unlink": cmd_unlink,
        "wake": cmd_wake,
    }

    handler = command_handlers.get(args.command)
    if not handler:
        sys.stderr.write(f"Unknown command: {args.command}\n")
        return 1

    try:
        return handler(args)
    except BrainError as err:
        if args.json:
            print(json.dumps({"error": str(err), "status": "error"}))
        else:
            sys.stderr.write(f"Error [{args.command}]: {err}\n")
        return 1
    except Exception as err:
        if args.json:
            print(json.dumps({"error": f"Internal error: {err}", "status": "error"}))
        else:
            sys.stderr.write(f"Unexpected error [{args.command}]: {err}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
