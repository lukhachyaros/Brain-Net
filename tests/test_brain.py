#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Comprehensive unittest test suite for project-brain brain.py
============================================================

Covers:
1. Import Parsers (Python, JS/TS, HTML, PHP, and dispatcher)
2. Sync (stale, deleted, new, empty reports)
3. Atomic Writes & File Locking (timeout, stale locks, concurrent writes)
4. Digest (generation, sections, token/char limits, 500+ nodes)
5. Init (structure, idempotence, marker injection, AGENTS.md preservation)
6. Query (exact ID match, lexical scoring, proximity boost, filters, depth)
7. Root Detection (current, parent, grandparent, override, errors, fallback)
8. Integration: 30-file multi-language project lifecycle
9. Note / Touch / Link / Unlink (creation, updates, schema validation)
10. Doctor (diagnostics, healthy checks, marker errors, stale locks)
11. Compact (node/edge deduplication, deletion purging, integrity)
12. Lint (orphan nodes, dangling edges, empty summaries, clean graph)

Constraints:
- Python 3.10+ stdlib only
- Cross-platform: Windows, Linux, macOS
- No placeholders or TODOs
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import http.server
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional
import unittest
from unittest import mock
import urllib.parse
import urllib.request

# Resolve path to brain.py
BRAIN_PY = Path(__file__).resolve().parent.parent / "project-brain" / "scripts" / "brain.py"
sys.path.insert(0, str(BRAIN_PY.parent))
import brain

# Executable for CLI subprocess invocations
PYTHON_EXE = sys.executable or "python"

# Base temporary directory on the same filesystem mount as brain.py.
# This prevents cross-drive mount issues on Windows (e.g. workspace on D: and system temp on C:).
TEST_TMP_BASE = BRAIN_PY.parent.parent.parent / ".test_tmp"
TEST_TMP_BASE.mkdir(parents=True, exist_ok=True)


def run_brain_cli(*args: str, cwd: Optional[Path] = None) -> subprocess.CompletedProcess[str]:
    """
    Invoke brain.py CLI via subprocess.
    In brain.py, --json and --root are top-level global parser flags.
    Any global flags in args are lifted to precede the subcommand for robust CLI invocation.
    """
    global_flags: List[str] = []
    subcmd_args: List[str] = []
    i = 0
    args_list = list(args)
    while i < len(args_list):
        arg = args_list[i]
        if arg == "--json":
            global_flags.append(arg)
            i += 1
        elif arg == "--root":
            global_flags.extend([arg, args_list[i + 1]])
            i += 2
        elif arg.startswith("--root="):
            global_flags.append(arg)
            i += 1
        else:
            subcmd_args.append(arg)
            i += 1

    cmd = [PYTHON_EXE, str(BRAIN_PY), *global_flags, *subcmd_args]
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


class BaseBrainTestCase(unittest.TestCase):
    """Base test case providing a temporary git-initialized project directory."""

    def setUp(self) -> None:
        self.temp_dir_obj = tempfile.TemporaryDirectory(dir=TEST_TMP_BASE)
        self.project_root = Path(self.temp_dir_obj.name).resolve()
        # Initialize dummy .git directory for root detection
        (self.project_root / ".git").mkdir(parents=True, exist_ok=True)
        self.storage = brain.BrainStorage(self.project_root)
        self.old_cwd = os.getcwd()
        os.chdir(self.project_root)

    def tearDown(self) -> None:
        os.chdir(self.old_cwd)
        try:
            self.temp_dir_obj.cleanup()
        except OSError:
            pass

    def create_file(self, rel_path: str, content: str = "") -> Path:
        """Helper to create a text file within the project root."""
        full_path = self.project_root / rel_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content, encoding="utf-8", newline="\n")
        return full_path

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Invoke CLI inside current project root."""
        return run_brain_cli(*args, cwd=self.project_root)


# ============================================================================
# 1. IMPORT PARSER TESTS (4 LANGUAGES + DISPATCHER)
# ============================================================================

class TestImportParsers(BaseBrainTestCase):
    """Unit tests for Python, JS/TS, HTML, and PHP import extraction."""

    # --- Python Parser ---

    def test_python_stdlib_imports_not_resolved(self) -> None:
        source_file = self.create_file(
            "app.py",
            "import os\n"
            "import sys\n"
            "from pathlib import Path\n"
            "from math import sqrt\n"
        )
        imports = brain.PythonImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, [], "Standard library imports should not resolve to project files.")

    def test_python_project_module_import(self) -> None:
        self.create_file("utils.py", "def add(a, b): return a + b\n")
        source_file = self.create_file("app.py", "import utils\n")
        imports = brain.PythonImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, ["file:utils.py"])

    def test_python_relative_sibling_import(self) -> None:
        self.create_file("pkg/sibling.py", "X = 42\n")
        source_file = self.create_file("pkg/main.py", "from . import sibling\n")
        imports = brain.PythonImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, ["file:pkg/sibling.py"])

    def test_python_relative_parent_import(self) -> None:
        self.create_file("pkg/parent.py", "def parent_func(): pass\n")
        source_file = self.create_file("pkg/sub/child.py", "from ..parent import parent_func\n")
        imports = brain.PythonImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, ["file:pkg/parent.py"])

    def test_python_multiline_import(self) -> None:
        self.create_file("models.py", "class User: pass\nclass Order: pass\n")
        source_file = self.create_file(
            "service.py",
            "from models import (\n"
            "    User,\n"
            "    Order,\n"
            ")\n"
        )
        imports = brain.PythonImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, ["file:models.py"])

    def test_python_comments_and_strings_ignored(self) -> None:
        self.create_file("fake.py", "# dummy\n")
        source_file = self.create_file(
            "edge.py",
            "# import fake\n"
            "doc = 'from fake import thing'\n"
            "query = '''import fake'''\n"
        )
        imports = brain.PythonImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, [])

    def test_python_syntax_error_handled_gracefully(self) -> None:
        source_file = self.create_file("broken.py", "def invalid syntax @#$ 123:\n")
        imports = brain.PythonImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, [])

    def test_python_self_import_discarded(self) -> None:
        source_file = self.create_file("loop.py", "import loop\n")
        imports = brain.PythonImportExtractor.extract(source_file, self.project_root)
        self.assertNotIn("file:loop.py", imports)

    # --- JavaScript / TypeScript Parser ---

    def test_jsts_static_and_type_imports(self) -> None:
        self.create_file("module.js", "export const x = 1;\n")
        self.create_file("types.ts", "export interface T {}\n")
        source_file = self.create_file(
            "index.ts",
            "import x from './module';\n"
            "import type { T } from './types';\n"
        )
        imports = brain.JsTsImportExtractor.extract(source_file, self.project_root)
        self.assertIn("file:module.js", imports)
        self.assertIn("file:types.ts", imports)

    def test_jsts_require_and_dynamic_imports(self) -> None:
        self.create_file("module.js", "module.exports = { val: 1 };\n")
        self.create_file("dynamic.js", "export default 42;\n")
        source_file = self.create_file(
            "loader.js",
            "const x = require('./module');\n"
            "const p = import('./dynamic');\n"
        )
        imports = brain.JsTsImportExtractor.extract(source_file, self.project_root)
        self.assertIn("file:module.js", imports)
        self.assertIn("file:dynamic.js", imports)

    def test_jsts_export_from(self) -> None:
        self.create_file("sub.js", "export const foo = 100;\n")
        source_file = self.create_file("reexport.js", "export { foo } from './sub';\n")
        imports = brain.JsTsImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, ["file:sub.js"])

    def test_jsts_index_resolution(self) -> None:
        self.create_file("components/index.tsx", "export const Button = () => null;\n")
        source_file = self.create_file("App.tsx", "import { Button } from './components';\n")
        imports = brain.JsTsImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, ["file:components/index.tsx"])

    def test_jsts_alias_resolution(self) -> None:
        self.create_file("src/utils/math.ts", "export const pi = 3.14;\n")
        source_file = self.create_file("src/main.ts", "import { pi } from '@/utils/math';\n")
        imports = brain.JsTsImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, ["file:src/utils/math.ts"])

    def test_jsts_external_packages_ignored(self) -> None:
        source_file = self.create_file("vendor.ts", "import React from 'react';\nimport _ from 'lodash';\n")
        imports = brain.JsTsImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, [])

    def test_jsts_multiline_import(self) -> None:
        self.create_file("service.ts", "export const a = 1; export const b = 2;\n")
        source_file = self.create_file(
            "client.ts",
            "import {\n"
            "    a,\n"
            "    b\n"
            "} from './service';\n"
        )
        imports = brain.JsTsImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, ["file:service.ts"])

    # --- HTML Parser ---

    def test_html_script_and_link_imports(self) -> None:
        self.create_file("app.js", "console.log('app');\n")
        self.create_file("mod.js", "console.log('mod');\n")
        self.create_file("style.css", "body { margin: 0; }\n")
        source_file = self.create_file(
            "index.html",
            "<!DOCTYPE html>\n"
            "<html>\n"
            "<head>\n"
            "  <link rel=\"stylesheet\" href=\"style.css\">\n"
            "</head>\n"
            "<body>\n"
            "  <script src=\"app.js\"></script>\n"
            "  <script type=\"module\" src=\"mod.js\"></script>\n"
            "</body>\n"
            "</html>\n"
        )
        imports = brain.HtmlImportExtractor.extract(source_file, self.project_root)
        self.assertIn("file:app.js", imports)
        self.assertIn("file:mod.js", imports)
        self.assertIn("file:style.css", imports)

    def test_html_external_and_query_strings(self) -> None:
        self.create_file("bundle.js", "/* bundle */\n")
        source_file = self.create_file(
            "page.html",
            "<script src=\"https://cdn.example.com/lib.js\"></script>\n"
            "<link rel=\"stylesheet\" href=\"//fonts.googleapis.com/css\">\n"
            "<script src=\"bundle.js?v=1.2.3#main\"></script>\n"
        )
        imports = brain.HtmlImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, ["file:bundle.js"])

    def test_html_root_relative_path(self) -> None:
        self.create_file("assets/logo.png", "")
        self.create_file("static/site.css", "h1 { color: red; }\n")
        source_file = self.create_file(
            "views/sub.html",
            "<link rel=\"stylesheet\" href=\"/static/site.css\">\n"
        )
        imports = brain.HtmlImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, ["file:static/site.css"])

    # --- PHP Parser ---

    def test_php_includes_and_requires(self) -> None:
        self.create_file("file.php", "<?php $a = 1;\n")
        self.create_file("lib.php", "<?php $b = 2;\n")
        self.create_file("helper.php", "<?php $c = 3;\n")
        self.create_file("config.php", "<?php $d = 4;\n")
        source_file = self.create_file(
            "index.php",
            "<?php\n"
            "include 'file.php';\n"
            "require_once 'lib.php';\n"
            "include_once('helper.php');\n"
            "require(\"config.php\");\n"
        )
        imports = brain.PhpImportExtractor.extract(source_file, self.project_root)
        self.assertIn("file:file.php", imports)
        self.assertIn("file:lib.php", imports)
        self.assertIn("file:helper.php", imports)
        self.assertIn("file:config.php", imports)

    def test_php_missing_files_ignored(self) -> None:
        source_file = self.create_file(
            "test.php",
            "<?php require 'nonexistent_lib.php';\n"
        )
        imports = brain.PhpImportExtractor.extract(source_file, self.project_root)
        self.assertEqual(imports, [])

    # --- Extractor Dispatcher & Config ---

    def test_extract_file_imports_dispatcher(self) -> None:
        self.create_file("dep.py", "x = 1\n")
        py_file = self.create_file("main.py", "import dep\n")
        txt_file = self.create_file("doc.txt", "import dep\n")

        config = brain.BrainConfig()
        py_imports = brain.extract_file_imports(py_file, self.project_root, config)
        self.assertEqual(py_imports, ["file:dep.py"])

        txt_imports = brain.extract_file_imports(txt_file, self.project_root, config)
        self.assertEqual(txt_imports, [])

        # Disabled language in config
        config.languages["py"] = False
        py_disabled = brain.extract_file_imports(py_file, self.project_root, config)
        self.assertEqual(py_disabled, [])


# ============================================================================
# 2. SYNC TESTS
# ============================================================================

class TestSync(BaseBrainTestCase):
    """Tests for filesystem state change detection via sync."""

    def test_sync_lifecycle(self) -> None:
        file_a = self.create_file("src/a.py", "print('hello a')\n")
        file_b = self.create_file("src/b.py", "print('hello b')\n")

        # Initial scan
        res_scan = self.run_cli("scan", "--json")
        self.assertEqual(res_scan.returncode, 0)

        # Baseline sync: nothing changed
        res_sync0 = self.run_cli("sync", "--json")
        self.assertEqual(res_sync0.returncode, 0)
        data0 = json.loads(res_sync0.stdout)
        self.assertEqual(data0["stale"], [])
        self.assertEqual(data0["deleted"], [])
        self.assertEqual(data0["new"], [])

        # 1. Modify file_a
        time.sleep(0.05)
        file_a.write_text("print('modified a')\n", encoding="utf-8")
        res_sync1 = self.run_cli("sync", "--json")
        self.assertEqual(res_sync1.returncode, 0)
        data1 = json.loads(res_sync1.stdout)
        self.assertEqual(data1["stale"], ["src/a.py"])
        self.assertEqual(data1["deleted"], [])
        self.assertEqual(data1["new"], [])

        # Verify node status updated to stale in storage
        nodes = self.storage.read_nodes()
        self.assertEqual(nodes["file:src/a.py"].status, "stale")

        # 2. Delete file_b
        file_b.unlink()
        res_sync2 = self.run_cli("sync", "--json")
        self.assertEqual(res_sync2.returncode, 0)
        data2 = json.loads(res_sync2.stdout)
        self.assertIn("src/b.py", data2["deleted"])

        nodes = self.storage.read_nodes()
        self.assertEqual(nodes["file:src/b.py"].status, "superseded")

        # 3. Add new file_c
        self.create_file("src/c.py", "print('new c')\n")
        res_sync3 = self.run_cli("sync", "--json")
        self.assertEqual(res_sync3.returncode, 0)
        data3 = json.loads(res_sync3.stdout)
        self.assertIn("src/c.py", data3["new"])

        nodes = self.storage.read_nodes()
        self.assertTrue(nodes["file:src/c.py"].needs_summary)

    def test_sync_plain_text_output(self) -> None:
        self.create_file("app.py", "x = 1\n")
        self.run_cli("scan")
        self.create_file("extra.py", "y = 2\n")

        # Plain text output should list newly added file line by line
        res = self.run_cli("sync")
        self.assertEqual(res.returncode, 0)
        lines = [ln.strip() for ln in res.stdout.strip().splitlines() if ln.strip()]
        self.assertIn("extra.py", lines)


# ============================================================================
# 3. ATOMIC WRITE + LOCK TESTS
# ============================================================================

class TestAtomicWriteAndLock(BaseBrainTestCase):
    """Tests for atomic file writing, platform locking, timeouts, and concurrency."""

    def test_atomic_write_text_replaces_atomically(self) -> None:
        target = self.project_root / "test.txt"
        brain.atomic_write_text(target, "first version\n")
        self.assertEqual(target.read_text(encoding="utf-8"), "first version\n")

        # Overwrite with atomic replacement
        brain.atomic_write_text(target, "second version\n")
        self.assertEqual(target.read_text(encoding="utf-8"), "second version\n")

        # Verify no temporary files remain
        tmp_files = list(self.project_root.glob(".test.txt.tmp.*"))
        self.assertEqual(tmp_files, [])

    def test_atomic_write_jsonl(self) -> None:
        target = self.project_root / "data.jsonl"
        records = [
            {"b": 2, "a": 1},
            {"z": 26, "m": 13},
        ]
        brain.atomic_write_jsonl(target, records)
        lines = target.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 2)
        # Verify JSON keys are sorted for stable diffs
        self.assertTrue(lines[0].startswith('{"a": 1, "b": 2}'))

    def test_file_lock_lifecycle(self) -> None:
        lock_file = self.project_root / ".test.lock"
        fl = brain.FileLock(lock_file, timeout=1.0)
        fl.acquire()
        self.assertTrue(lock_file.exists())
        fl.release()
        self.assertTrue(lock_file.exists())

    def test_file_lock_timeout(self) -> None:
        lock_file = self.project_root / ".timeout.lock"
        fl1 = brain.FileLock(lock_file, timeout=1.0)
        fl1.acquire()

        fl2 = brain.FileLock(lock_file, timeout=0.15)
        try:
            with self.assertRaises(brain.BrainLockTimeoutError):
                fl2.acquire()
        finally:
            fl1.release()

    def test_stale_lock_detection(self) -> None:
        lock_file = self.project_root / ".stale.lock"
        lock_file.write_text("pid=9999\ntime=past\n", encoding="utf-8")
        # Set mtime to 120 seconds in the past
        past_time = time.time() - 120.0
        os.utime(lock_file, (past_time, past_time))

        fl = brain.FileLock(lock_file, timeout=1.0, stale_age=60.0)
        # Old lock metadata must never be unlinked before OS lock acquisition.
        fl.acquire()
        fl.release()
        self.assertTrue(lock_file.exists())

    def test_concurrent_writes_threads(self) -> None:
        """Simulate two simultaneous threads writing nodes to storage without data loss."""
        errors: List[Exception] = []

        def worker(thread_idx: int) -> None:
            try:
                for item_idx in range(5):
                    nid = f"concept:t{thread_idx}_item{item_idx}"
                    node = brain.Node(
                        id=nid,
                        type="concept",
                        title=f"Node {thread_idx}-{item_idx}",
                        summary=f"Summary for {nid}",
                    )
                    self.storage.append_node(node)
            except Exception as err:
                errors.append(err)

        threads = [threading.Thread(target=worker, args=(1,)), threading.Thread(target=worker, args=(2,))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        nodes = self.storage.read_nodes()
        self.assertEqual(len(nodes), 10, "Both simultaneous writes must succeed without data loss.")


# ============================================================================
# 4. DIGEST TESTS
# ============================================================================

class TestDigest(BaseBrainTestCase):
    """Tests for INDEX.md generation, section rendering, and 8000 char capping."""

    def test_digest_generates_index_file(self) -> None:
        self.run_cli("init")
        node = brain.Node(
            id="file:src/main.py",
            type="file",
            title="main.py",
            path="src/main.py",
            summary="Application entrypoint",
            status="active",
        )
        self.storage.append_node(node)

        res = self.run_cli("digest", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertEqual(data["status"], "ok")
        self.assertTrue(self.storage.index_path.exists())

    def test_digest_contains_expected_sections(self) -> None:
        self.run_cli("init")
        # Add diverse nodes
        n_file = brain.Node(id="file:app.py", type="file", title="app.py", path="app.py", summary="Core app")
        n_dec = brain.Node(id="decision:20261119-auth", type="decision", title="Use JWT", summary="Stateless auth")
        n_task = brain.Node(id="task:20261119-clean", type="task", title="Cleanup code", summary="Refactor", status="active")
        n_stale = brain.Node(id="file:stale.py", type="file", title="stale.py", path="stale.py", status="stale")
        n_sum = brain.Node(id="file:needs.py", type="file", title="needs.py", path="needs.py", needs_summary=True)

        self.storage.append_nodes([n_file, n_dec, n_task, n_stale, n_sum])
        edge = brain.Edge(src=n_file.id, dst=n_dec.id, type="implements")
        self.storage.append_edge(edge)

        self.run_cli("digest")
        content = self.storage.index_path.read_text(encoding="utf-8")

        self.assertIn("# Project Brain Index", content)
        self.assertIn("## Description", content)
        self.assertIn("## Main Modules", content)
        self.assertIn("## Central Nodes", content)
        self.assertIn("## Recent Decisions", content)
        self.assertIn("## Stale Files (Need Re-reading)", content)
        self.assertIn("## Nodes Needing Summary", content)
        self.assertIn("## Open Tasks", content)

    def test_digest_stay_within_limit_with_500_nodes(self) -> None:
        nodes: Dict[str, brain.Node] = {}
        for i in range(500):
            nid = f"file:module_{i:03d}.py"
            nodes[nid] = brain.Node(
                id=nid,
                type="file",
                title=f"module_{i:03d}.py",
                path=f"module_{i:03d}.py",
                summary=f"Detailed summary for module {i} explaining role and dependencies.",
                needs_summary=True,
                status="active",
            )

        config = brain.BrainConfig()
        content = brain.generate_index_content(self.project_root, config, nodes, [])
        self.assertLessEqual(
            len(content),
            brain.MAX_INDEX_CHARACTERS,
            f"Digest length ({len(content)}) exceeded limit {brain.MAX_INDEX_CHARACTERS}",
        )


# ============================================================================
# 5. INIT TESTS
# ============================================================================

class TestInit(BaseBrainTestCase):
    """Tests for brain init, idempotence, marker injection, and gitignore."""

    def test_init_creates_structure(self) -> None:
        res = self.run_cli("init", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertEqual(data["bootstrap"]["scan"], "ok")
        self.assertEqual(data["bootstrap"]["digest"], "ok")
        self.assertTrue((self.project_root / ".brain").is_dir())
        self.assertTrue((self.project_root / ".brain" / "config.json").is_file())
        self.assertTrue((self.project_root / ".brain" / "nodes.jsonl").is_file())
        self.assertTrue((self.project_root / ".brain" / "edges.jsonl").is_file())
        self.assertTrue((self.project_root / ".brain" / "INDEX.md").is_file())

    def test_init_can_skip_automatic_bootstrap(self) -> None:
        res = self.run_cli("init", "--skip-bootstrap", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertEqual(data["bootstrap"]["scan"], "skipped")
        self.assertEqual(data["bootstrap"]["digest"], "skipped")

    def test_init_is_idempotent(self) -> None:
        res1 = self.run_cli("init")
        self.assertEqual(res1.returncode, 0)
        res2 = self.run_cli("init")
        self.assertEqual(res2.returncode, 0)

        # Ensure .gitignore has only one lock entry
        gi = (self.project_root / ".gitignore").read_text(encoding="utf-8")
        self.assertEqual(gi.count(".brain/*.lock"), 1)

    def test_init_dry_run_makes_no_changes(self) -> None:
        res = self.run_cli("init", "--dry-run", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertTrue(data["dry_run"])
        self.assertFalse((self.project_root / ".brain").exists())
        self.assertFalse((self.project_root / "AGENTS.md").exists())

    def test_init_can_skip_instruction_injection(self) -> None:
        res = self.run_cli("init", "--no-instruction-injection", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertEqual(data["injected_files"], [])
        self.assertTrue((self.project_root / ".brain").is_dir())
        self.assertFalse((self.project_root / "AGENTS.md").exists())

    def test_init_preserves_existing_agents_md(self) -> None:
        header_text = "# Custom Organization Rules\n\n- Rule 1: Always write tests\n- Rule 2: Keep it DRY\n"
        self.create_file("AGENTS.md", header_text)

        res = self.run_cli("init")
        self.assertEqual(res.returncode, 0)

        content = (self.project_root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue(content.startswith("# Custom Organization Rules"))
        self.assertIn("Rule 1: Always write tests", content)
        self.assertIn("<!-- BRAIN:START", content)
        self.assertIn("<!-- BRAIN:END -->", content)

    def test_init_marker_replacement(self) -> None:
        initial_doc = (
            "Top comment\n\n"
            "<!-- BRAIN:START — managed by project-brain, do not edit this block -->\n"
            "Old brain instructions\n"
            "<!-- BRAIN:END -->\n\n"
            "Bottom footer\n"
        )
        self.create_file("GEMINI.md", initial_doc)
        res = self.run_cli("init")
        self.assertEqual(res.returncode, 0)

        content = (self.project_root / "GEMINI.md").read_text(encoding="utf-8")
        self.assertIn("Top comment", content)
        self.assertIn("Bottom footer", content)
        self.assertNotIn("Old brain instructions", content)
        self.assertEqual(content.count("<!-- BRAIN:START"), 1)
        self.assertEqual(content.count("<!-- BRAIN:END -->"), 1)


# ============================================================================
# 6. QUERY TESTS
# ============================================================================

class TestQuery(BaseBrainTestCase):
    """Tests for graph search scoring, exact matches, proximity, and filtering."""

    def test_superseded_nodes_are_excluded(self) -> None:
        active = brain.Node(id="decision:new", type="decision", title="New Strategy", summary="Use the new approach")
        old = brain.Node(id="decision:old", type="decision", title="Old Strategy", summary="Use the old approach", status="superseded")
        edge = brain.Edge(src="decision:new", dst="decision:old", type="supersedes")
        engine = brain.GraphQueryEngine(
            {"decision:new": active, "decision:old": old},
            [edge],
        )

        results = engine.query("Strategy")
        self.assertEqual([r[0].id for r in results], ["decision:new"])
        self.assertGreater(engine.last_superseded_filtered, 0)

    def test_adaptive_depth_for_exact_id(self) -> None:
        n1 = brain.Node(id="n1", type="concept", title="Exact", summary="Target")
        n2 = brain.Node(id="n2", type="concept", title="Neighbor", summary="One hop")
        n3 = brain.Node(id="n3", type="concept", title="Deep", summary="Two hops")
        edge1 = brain.Edge(src="n1", dst="n2", type="relates_to")
        edge2 = brain.Edge(src="n2", dst="n3", type="relates_to")
        engine = brain.GraphQueryEngine({"n1": n1, "n2": n2, "n3": n3}, [edge1, edge2])

        results = engine.query("n1", max_depth=None)
        ids = [r[0].id for r in results]
        self.assertIn("n2", ids)
        self.assertNotIn("n3", ids)
        self.assertEqual(engine.last_depth, 1)

    def test_token_budget_limits_retrieval(self) -> None:
        nodes = {
            f"n{i}": brain.Node(
                id=f"n{i}",
                type="concept",
                title=f"Keyword Target {i}",
                summary="x" * 280,
            )
            for i in range(10)
        }
        engine = brain.GraphQueryEngine(nodes, [])

        results = engine.query("Keyword", max_depth=1, top_k=20, token_budget=100)
        self.assertLess(len(results), len(nodes))

    def test_exact_id_match_scores_highest(self) -> None:
        n1 = brain.Node(id="file:database.py", type="file", title="Database Helper", summary="DB connection pool")
        n2 = brain.Node(id="file:other.py", type="file", title="database.py reference", summary="Uses database.py")
        engine = brain.GraphQueryEngine({n1.id: n1, n2.id: n2}, [])

        results = engine.query("file:database.py")
        self.assertGreater(len(results), 0)
        top_node, top_score, _ = results[0]
        self.assertEqual(top_node.id, "file:database.py")
        self.assertGreaterEqual(top_score, 100.0)

    def test_title_match_scores_higher_than_summary(self) -> None:
        n_title = brain.Node(id="n1", type="concept", title="Authentication Service", summary="Handles logins")
        n_summary = brain.Node(id="n2", type="concept", title="Security Helper", summary="Assists with Authentication")
        engine = brain.GraphQueryEngine({n_title.id: n_title, n_summary.id: n_summary}, [])

        results = engine.query("Authentication")
        self.assertEqual(results[0][0].id, "n1", "Title match (+10) must outscore summary match (+5).")
        self.assertGreater(results[0][1], results[1][1])

    def test_graph_proximity_boost(self) -> None:
        # A matches query; B is connected to A; C is isolated and unlinked
        node_a = brain.Node(id="node_a", type="concept", title="Payment Gateway", summary="Processes credit cards")
        node_b = brain.Node(id="node_b", type="concept", title="Receipt Generator", summary="Creates invoices")
        node_c = brain.Node(id="node_c", type="concept", title="Unrelated Utility", summary="Formatting strings")

        edge_ab = brain.Edge(src="node_a", dst="node_b", type="depends_on")
        engine = brain.GraphQueryEngine(
            {"node_a": node_a, "node_b": node_b, "node_c": node_c},
            [edge_ab],
        )

        results = engine.query("Payment", max_depth=1)
        res_ids = [r[0].id for r in results]
        self.assertIn("node_a", res_ids)
        self.assertIn("node_b", res_ids, "Connected neighbor node_b should be boosted into results.")
        self.assertNotIn("node_c", res_ids)

    def test_query_type_filter(self) -> None:
        n_file = brain.Node(id="file:auth.py", type="file", title="Auth Code", summary="Auth logic")
        n_dec = brain.Node(id="decision:auth", type="decision", title="Auth Strategy", summary="Auth decisions")
        engine = brain.GraphQueryEngine({n_file.id: n_file, n_dec.id: n_dec}, [])

        res_dec = engine.query("Auth", filter_type="decision")
        self.assertEqual(len(res_dec), 1)
        self.assertEqual(res_dec[0][0].type, "decision")

    def test_query_depth_parameter(self) -> None:
        # Chain: N1 -> N2 -> N3
        n1 = brain.Node(id="n1", type="concept", title="KeywordTarget", summary="Seed")
        n2 = brain.Node(id="n2", type="concept", title="HopOne", summary="Intermediate")
        n3 = brain.Node(id="n3", type="concept", title="HopTwo", summary="Deep")

        e1 = brain.Edge(src="n1", dst="n2", type="relates_to")
        e2 = brain.Edge(src="n2", dst="n3", type="relates_to")

        engine = brain.GraphQueryEngine({"n1": n1, "n2": n2, "n3": n3}, [e1, e2])

        res_d1 = [r[0].id for r in engine.query("KeywordTarget", max_depth=1)]
        self.assertIn("n1", res_d1)
        self.assertIn("n2", res_d1)
        self.assertNotIn("n3", res_d1)

        res_d2 = [r[0].id for r in engine.query("KeywordTarget", max_depth=2)]
        self.assertIn("n3", res_d2)

    def test_query_cli_json(self) -> None:
        self.run_cli("init")
        node = brain.Node(id="file:search.py", type="file", title="Search Engine", summary="Query tool")
        self.storage.append_node(node)

        res = self.run_cli("query", "Search", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertEqual(data["query"], "Search")
        self.assertEqual(data["results"][0]["node"]["id"], "file:search.py")


# ============================================================================
# 7. ROOT DETECTION TESTS
# ============================================================================

class TestRootDetection(unittest.TestCase):
    """Tests for project root discovery via .git and explicit overrides."""

    def setUp(self) -> None:
        self.temp_dir_obj = tempfile.TemporaryDirectory(dir=TEST_TMP_BASE)
        self.test_dir = Path(self.temp_dir_obj.name).resolve()
        self.old_cwd = os.getcwd()

    def tearDown(self) -> None:
        os.chdir(self.old_cwd)
        try:
            self.temp_dir_obj.cleanup()
        except OSError:
            pass

    def test_find_root_in_current_directory(self) -> None:
        (self.test_dir / ".git").mkdir()
        os.chdir(self.test_dir)
        detected = brain.find_project_root()
        self.assertEqual(detected, self.test_dir)

    def test_find_root_in_parent_directory(self) -> None:
        (self.test_dir / ".git").mkdir()
        child_dir = self.test_dir / "subdir"
        child_dir.mkdir()
        os.chdir(child_dir)
        detected = brain.find_project_root()
        self.assertEqual(detected, self.test_dir)

    def test_find_root_in_grandparent_directory(self) -> None:
        (self.test_dir / ".git").mkdir()
        deep_dir = self.test_dir / "a" / "b"
        deep_dir.mkdir(parents=True)
        os.chdir(deep_dir)
        detected = brain.find_project_root()
        self.assertEqual(detected, self.test_dir)

    def test_root_flag_overrides_detection(self) -> None:
        other_dir = self.test_dir / "other_project"
        other_dir.mkdir()
        (self.test_dir / ".git").mkdir()
        os.chdir(self.test_dir)
        detected = brain.find_project_root(explicit_root=other_dir)
        self.assertEqual(detected, other_dir)

    def test_invalid_root_flag_raises_error(self) -> None:
        nonexistent = self.test_dir / "does_not_exist_12345"
        with self.assertRaises(brain.BrainError):
            brain.find_project_root(explicit_root=nonexistent)

    def test_fallback_when_no_git_and_no_root(self) -> None:
        # Use a temporary directory outside of any git repository tree
        old_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as sys_temp:
            plain_dir = Path(sys_temp).resolve()
            has_git = any((p / ".git").exists() for p in [plain_dir] + list(plain_dir.parents))
            if not has_git:
                try:
                    os.chdir(plain_dir)
                    detected = brain.find_project_root()
                    self.assertEqual(detected, plain_dir)
                finally:
                    os.chdir(old_cwd)


# ============================================================================
# 8. INTEGRATION TEST: 30-FILE MULTI-LANGUAGE PROJECT
# ============================================================================

class TestIntegration30Files(BaseBrainTestCase):
    """
    End-to-end integration test creating a 30-file multi-language codebase,
    exercising init, scan, sync, touch, note, digest, lint, compact, and query.
    """

    def test_full_lifecycle_30_files(self) -> None:
        # Create 30 files across 5 directories with cross-file imports
        # Group 1: backend (Python) - 7 files
        self.create_file("backend/models.py", "class BaseModel: pass\nclass User(BaseModel): pass\n")
        self.create_file("backend/utils.py", "def hash_pwd(pwd): return pwd[::-1]\n")
        self.create_file("backend/config.py", "DATABASE_URL = 'sqlite:///test.db'\n")
        self.create_file("backend/db.py", "from backend.models import User\nclass DB: pass\n")
        self.create_file("backend/auth.py", "from backend.models import User\nfrom backend.utils import hash_pwd\n")
        self.create_file("backend/helpers.py", "from backend.config import DATABASE_URL\n")
        self.create_file("backend/server.py", "from backend.auth import User\nfrom backend.helpers import DATABASE_URL\n")

        # Group 2: frontend (JS / TS) - 8 files
        self.create_file("frontend/types.ts", "export interface UserProfile { id: string; }\n")
        self.create_file("frontend/utils.js", "export function formatDate(d) { return d.toISOString(); }\n")
        self.create_file("frontend/api.ts", "import type { UserProfile } from './types';\nexport const fetchUser = () => null;\n")
        self.create_file("frontend/components.js", "import { formatDate } from './utils';\nexport const Card = null;\n")
        self.create_file("frontend/header.ts", "import { Card } from './components';\nexport const Header = () => Card;\n")
        self.create_file("frontend/footer.ts", "import { Card } from './components';\nexport const Footer = () => Card;\n")
        self.create_file("frontend/bundle.js", "/* compiled bundle */\n")
        self.create_file("frontend/app.ts", "import { Header } from './header';\nimport { Footer } from './footer';\nimport { fetchUser } from './api';\n")

        # Group 3: web (HTML / CSS) - 5 files
        self.create_file("web/style.css", "body { margin: 0; font-family: sans-serif; }\n")
        self.create_file("web/index.html", "<!DOCTYPE html><link rel=\"stylesheet\" href=\"style.css\"><script src=\"/frontend/bundle.js\"></script>\n")
        self.create_file("web/about.html", "<!DOCTYPE html><link rel=\"stylesheet\" href=\"style.css\"><script src=\"/frontend/bundle.js\"></script>\n")
        self.create_file("web/login.html", "<!DOCTYPE html><link rel=\"stylesheet\" href=\"style.css\"><script src=\"/frontend/bundle.js\"></script>\n")
        self.create_file("web/dashboard.html", "<!DOCTYPE html><link rel=\"stylesheet\" href=\"style.css\"><script src=\"/frontend/bundle.js\"></script>\n")

        # Group 4: legacy (PHP) - 7 files
        self.create_file("legacy/config.php", "<?php define('DB_HOST', 'localhost');\n")
        self.create_file("legacy/util.php", "<?php require 'config.php'; function clean($s) { return trim($s); }\n")
        self.create_file("legacy/db.php", "<?php require 'util.php'; class LegacyDB {}\n")
        self.create_file("legacy/session.php", "<?php include 'db.php'; class Session {}\n")
        self.create_file("legacy/auth.php", "<?php require_once 'db.php'; function verify_user() {}\n")
        self.create_file("legacy/user.php", "<?php require_once 'auth.php'; class UserModel {}\n")
        self.create_file("legacy/index.php", "<?php include 'user.php'; include 'session.php';\n")

        # Group 5: common (Python) - 3 files
        self.create_file("common/constants.py", "APP_NAME = 'BrainNet'\n")
        self.create_file("common/schema.py", "from common.constants import APP_NAME\nclass Schema: pass\n")
        self.create_file("common/validator.py", "from common.schema import Schema\nclass Validator: pass\n")

        # Verify exactly 30 source files
        all_created_files = [
            p for p in self.project_root.rglob("*")
            if p.is_file() and not p.as_posix().endswith((".git", ".lock"))
        ]
        self.assertEqual(len(all_created_files), 30)

        # 1. brain init
        res_init = self.run_cli("init", "--skip-bootstrap", "--json")
        self.assertEqual(res_init.returncode, 0)
        self.assertTrue((self.project_root / ".brain").exists())

        # 2. brain scan
        res_scan = self.run_cli("scan", "--json")
        self.assertEqual(res_scan.returncode, 0)
        scan_data = json.loads(res_scan.stdout)
        self.assertGreaterEqual(scan_data["scanned_files"], 30)
        self.assertGreaterEqual(scan_data["new_nodes"], 30)
        self.assertGreater(scan_data["edges_found"], 15)

        # Verify all 30 source files were indexed into nodes
        scanned_nodes = self.storage.read_nodes()
        for f in all_created_files:
            rel = f.relative_to(self.project_root).as_posix()
            self.assertIn(f"file:{rel}", scanned_nodes)

        # 3. Touch all 30 nodes with summaries and link any unlinked docs/files to establish clean baseline
        nodes = self.storage.read_nodes()
        edges = self.storage.read_edges()
        connected_ids = {e.src for e in edges} | {e.dst for e in edges}
        for nid, node in nodes.items():
            if node.type == "file" and node.path:
                self.run_cli("touch", node.path, "--summary", f"Role summary for {node.path}")
                if nid not in connected_ids:
                    res_lk = self.run_cli("link", nid, "file:backend/server.py", "--type", "relates_to")
                    self.assertEqual(res_lk.returncode, 0)
                    connected_ids.add(nid)

        # 4. Modify 3 files
        time.sleep(0.05)
        (self.project_root / "backend/server.py").write_text("# Updated server\nimport backend.auth\n", encoding="utf-8")
        (self.project_root / "frontend/app.ts").write_text("// Updated app\nimport './api';\n", encoding="utf-8")
        (self.project_root / "legacy/index.php").write_text("<?php // updated\ninclude 'session.php';\n", encoding="utf-8")

        # 5. brain sync
        res_sync = self.run_cli("sync", "--json")
        self.assertEqual(res_sync.returncode, 0)
        sync_data = json.loads(res_sync.stdout)
        expected_stale = sorted(["backend/server.py", "frontend/app.ts", "legacy/index.php"])
        self.assertEqual(sorted(sync_data["stale"]), expected_stale)
        self.assertEqual(sync_data["new"], [])
        self.assertEqual(sync_data["deleted"], [])

        # 6. brain touch on the 3 files
        for fpath in expected_stale:
            res_touch = self.run_cli("touch", fpath, "--summary", f"Refreshed summary for {fpath}")
            self.assertEqual(res_touch.returncode, 0)

        nodes_after_touch = self.storage.read_nodes()
        for fpath in expected_stale:
            nid = f"file:{fpath}"
            self.assertEqual(nodes_after_touch[nid].status, "active")
            self.assertFalse(nodes_after_touch[nid].needs_summary)

        # 7. brain note: create thought linked to server.py
        res_note = self.run_cli(
            "note",
            "--type", "thought",
            "--title", "API Gateway Architecture",
            "--summary", "Evaluating centralized routing vs direct endpoint calls.",
            "--link", "file:backend/server.py:relates_to",
            "--json",
        )
        self.assertEqual(res_note.returncode, 0)
        note_data = json.loads(res_note.stdout)
        self.assertEqual(note_data["node"]["type"], "thought")

        # 8. brain digest
        res_digest = self.run_cli("digest", "--json")
        self.assertEqual(res_digest.returncode, 0)
        digest_data = json.loads(res_digest.stdout)
        self.assertLessEqual(digest_data["character_count"], brain.MAX_INDEX_CHARACTERS)
        self.assertTrue(self.storage.index_path.exists())

        # 9. brain compact & lint
        # Compact uncompacted append-log entries so lint passes cleanly
        self.run_cli("compact")
        res_lint = self.run_cli("lint", "--json")
        self.assertEqual(res_lint.returncode, 0, msg=f"Lint failed with: {res_lint.stdout}\nerr: {res_lint.stderr}")
        lint_data = json.loads(res_lint.stdout)
        self.assertTrue(lint_data["clean"])
        self.assertEqual(lint_data["issue_count"], 0)

        # 10. brain compact
        res_compact = self.run_cli("compact", "--json")
        self.assertEqual(res_compact.returncode, 0)
        compact_data = json.loads(res_compact.stdout)
        self.assertEqual(compact_data["status"], "ok")

        # 11. brain query
        res_query = self.run_cli("query", "server", "--json")
        self.assertEqual(res_query.returncode, 0)
        query_data = json.loads(res_query.stdout)
        self.assertGreater(len(query_data["results"]), 0)


# ============================================================================
# 9. NOTE / TOUCH / LINK / UNLINK TESTS
# ============================================================================

class TestNoteTouchLink(BaseBrainTestCase):
    """Tests for note creation validation, touch updates, link and unlink."""

    def test_supersede_marks_old_decision(self) -> None:
        self.run_cli("init")
        old_res = self.run_cli(
            "note",
            "--type", "decision",
            "--title", "Old Database",
            "--summary", "Use SQLite.",
            "--link", "concept:database:relates_to",
            "--json",
        )
        old_id = json.loads(old_res.stdout)["node"]["id"]

        new_res = self.run_cli(
            "note",
            "--type", "decision",
            "--title", "New Database",
            "--summary", "Use PostgreSQL.",
            "--link", f"{old_id}:supersedes",
            "--json",
        )
        self.assertEqual(new_res.returncode, 0)
        data = json.loads(new_res.stdout)
        self.assertIn(old_id, data["superseded_nodes"])

        nodes = self.storage.read_nodes()
        self.assertEqual(nodes[old_id].status, "superseded")

    def test_note_creates_node_and_edges(self) -> None:
        self.run_cli("init")
        self.create_file("db.py", "pass\n")
        self.run_cli("scan")

        res = self.run_cli(
            "note",
            "--type", "decision",
            "--title", "Use PostgreSQL",
            "--summary", "Selected for reliability and JSON support.",
            "--link", "file:db.py:implements",
            "--json",
        )
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertEqual(data["node"]["type"], "decision")
        self.assertEqual(len(data["created_edges"]), 1)
        self.assertEqual(data["created_edges"][0]["type"], "implements")

    def test_note_without_link_on_thought_or_decision_fails(self) -> None:
        self.run_cli("init")
        # decision without --link must fail validation
        res_dec = self.run_cli(
            "note",
            "--type", "decision",
            "--title", "Missing Link Decision",
            "--summary", "This should fail validation.",
        )
        self.assertNotEqual(res_dec.returncode, 0)

        # thought without --link must fail validation
        res_thought = self.run_cli(
            "note",
            "--type", "thought",
            "--title", "Missing Link Thought",
            "--summary", "This should fail validation.",
        )
        self.assertNotEqual(res_thought.returncode, 0)

    def test_note_without_link_on_task_or_bug_succeeds(self) -> None:
        self.run_cli("init")
        res_task = self.run_cli(
            "note",
            "--type", "task",
            "--title", "Refactor Logging",
            "--summary", "Switch from print to logging module.",
            "--json",
        )
        self.assertEqual(res_task.returncode, 0)

        res_bug = self.run_cli(
            "note",
            "--type", "bug",
            "--title", "Memory Leak in Buffer",
            "--summary", "Unclosed stream in parser.",
            "--json",
        )
        self.assertEqual(res_bug.returncode, 0)

    def test_touch_updates_sha1_and_summary(self) -> None:
        self.run_cli("init")
        f = self.create_file("core.py", "VERSION = 1\n")
        self.run_cli("scan")

        f.write_text("VERSION = 2\n", encoding="utf-8")
        self.run_cli("sync")

        res_touch = self.run_cli("touch", "core.py", "--summary", "Application core constants")
        self.assertEqual(res_touch.returncode, 0)

        nodes = self.storage.read_nodes()
        node = nodes["file:core.py"]
        self.assertEqual(node.status, "active")
        self.assertFalse(node.needs_summary)
        self.assertEqual(node.summary, "Application core constants")
        self.assertEqual(node.sha1, brain.compute_file_sha1(f))

    def test_touch_creates_new_node_if_missing(self) -> None:
        self.run_cli("init")
        self.create_file("adhoc.py", "pass\n")
        res = self.run_cli("touch", "adhoc.py", "--summary", "Ad-hoc utility script", "--json")
        self.assertEqual(res.returncode, 0)

        nodes = self.storage.read_nodes()
        self.assertIn("file:adhoc.py", nodes)
        self.assertEqual(nodes["file:adhoc.py"].summary, "Ad-hoc utility script")

    def test_link_and_unlink(self) -> None:
        self.run_cli("init")
        n1 = brain.Node(id="concept:a", type="concept", title="A", summary="Node A")
        n2 = brain.Node(id="concept:b", type="concept", title="B", summary="Node B")
        self.storage.append_nodes([n1, n2])

        # Link A -> B
        res_link = self.run_cli("link", "concept:a", "concept:b", "--type", "depends_on", "--weight", "0.75", "--json")
        self.assertEqual(res_link.returncode, 0)

        edges = self.storage.read_edges()
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0].src, "concept:a")
        self.assertEqual(edges[0].dst, "concept:b")
        self.assertEqual(edges[0].weight, 0.75)

        # Unlink A -> B
        res_unlink = self.run_cli("unlink", "concept:a", "concept:b", "--type", "depends_on", "--json")
        self.assertEqual(res_unlink.returncode, 0)

        edges_after = self.storage.read_edges()
        self.assertEqual(edges_after, [], "Unlinked edge should be excluded from active edges.")

    def test_link_validates_node_existence(self) -> None:
        self.run_cli("init")
        n1 = brain.Node(id="concept:real", type="concept", title="Real", summary="Real node")
        self.storage.append_node(n1)

        # Link to missing destination
        res1 = self.run_cli("link", "concept:real", "concept:missing", "--type", "relates_to")
        self.assertNotEqual(res1.returncode, 0)

        # Link from missing source
        res2 = self.run_cli("link", "concept:missing", "concept:real", "--type", "relates_to")
        self.assertNotEqual(res2.returncode, 0)


# ============================================================================
# 10. DOCTOR TESTS
# ============================================================================

class TestDoctor(BaseBrainTestCase):
    """Tests for doctor environment and repository health checks."""

    def test_doctor_healthy_project(self) -> None:
        self.run_cli("init", "--skip-bootstrap")
        res = self.run_cli("doctor", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertTrue(data["healthy"])
        self.assertEqual(data["issues"], [])

    def test_doctor_handles_missing_brain_dir(self) -> None:
        # Before init, .brain/ does not exist. doctor should create and verify it.
        res = self.run_cli("doctor", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertTrue(data["healthy"])

    def test_doctor_detects_marker_mismatch(self) -> None:
        self.run_cli("init")
        # Introduce broken markers in AGENTS.md
        self.create_file(
            "AGENTS.md",
            "<!-- BRAIN:START -->\nMissing closing marker\n"
        )
        res = self.run_cli("doctor", "--json")
        self.assertNotEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertFalse(data["healthy"])
        checks = [iss["check"] for iss in data["issues"]]
        self.assertIn("marker_mismatch", checks)

    def test_doctor_detects_stale_lock(self) -> None:
        self.run_cli("init")
        stale_lock = self.storage.brain_dir / ".nodes.lock"
        stale_lock.write_text("pid=1234\n", encoding="utf-8")
        past_time = time.time() - 100.0
        os.utime(stale_lock, (past_time, past_time))

        res = self.run_cli("doctor", "--json")
        self.assertNotEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertFalse(data["healthy"])
        checks = [iss["check"] for iss in data["issues"]]
        self.assertIn("stale_lock", checks)

    def test_doctor_detects_corrupted_jsonl(self) -> None:
        self.run_cli("init")
        # Write corrupted JSON to nodes.jsonl
        self.storage.nodes_path.write_text('{"id": "node1", "title": "bad json"\n', encoding="utf-8")

        res = self.run_cli("doctor", "--json")
        self.assertNotEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertFalse(data["healthy"])
        checks = [iss["check"] for iss in data["issues"]]
        self.assertIn("jsonl_syntax", checks)


# ============================================================================
# 11. COMPACT TESTS
# ============================================================================

class TestCompact(BaseBrainTestCase):
    """Tests for JSONL compaction, record deduplication, and deleted purging."""

    def test_compact_keeps_latest_node_version(self) -> None:
        self.run_cli("init", "--skip-bootstrap")
        v1 = brain.Node(id="file:config.py", type="file", title="config.py v1", summary="Initial")
        v2 = brain.Node(id="file:config.py", type="file", title="config.py v2", summary="Intermediate")
        v3 = brain.Node(id="file:config.py", type="file", title="config.py v3", summary="Latest version")

        # Append sequentially to simulate append-only updates
        self.storage.append_node(v1)
        self.storage.append_node(v2)
        self.storage.append_node(v3)

        raw_lines_before = self.storage.nodes_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(raw_lines_before), 3)

        res = self.run_cli("compact", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertEqual(data["nodes_compacted"], 2)

        raw_lines_after = self.storage.nodes_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(raw_lines_after), 1)

        nodes = self.storage.read_nodes()
        self.assertEqual(nodes["file:config.py"].title, "config.py v3")
        self.assertEqual(nodes["file:config.py"].summary, "Latest version")

    def test_compact_deduplicates_edges(self) -> None:
        self.run_cli("init")
        e1 = brain.Edge(src="n1", dst="n2", type="imports", weight=0.5)
        e2 = brain.Edge(src="n1", dst="n2", type="imports", weight=1.0)

        self.storage.append_edge(e1)
        self.storage.append_edge(e2)

        res = self.run_cli("compact", "--json")
        self.assertEqual(res.returncode, 0)

        edges = self.storage.read_edges()
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0].weight, 1.0)

    def test_compact_purges_deleted_edges(self) -> None:
        self.run_cli("init")
        e = brain.Edge(src="n1", dst="n2", type="relates_to", weight=1.0)
        e_del = brain.Edge(src="n1", dst="n2", type="relates_to", deleted=True)

        self.storage.append_edge(e)
        self.storage.append_edge(e_del)

        self.run_cli("compact")
        edges = self.storage.read_edges()
        self.assertEqual(edges, [])

        # Verify physical file contains 0 lines
        edge_lines = [ln for ln in self.storage.edges_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(edge_lines), 0)

    def test_compact_preserves_data_integrity(self) -> None:
        self.run_cli("init", "--skip-bootstrap")
        n1 = brain.Node(id="node:1", type="concept", title="First", summary="Sum 1")
        n2 = brain.Node(id="node:2", type="concept", title="Second", summary="Sum 2")
        edge = brain.Edge(src="node:1", dst="node:2", type="relates_to")

        self.storage.append_nodes([n1, n2])
        self.storage.append_edge(edge)

        self.run_cli("compact")

        nodes = self.storage.read_nodes()
        edges = self.storage.read_edges()
        self.assertEqual(len(nodes), 2)
        self.assertEqual(len(edges), 1)
        self.assertEqual(nodes["node:1"].title, "First")
        self.assertEqual(nodes["node:2"].title, "Second")


# ============================================================================
# 12. LINT TESTS
# ============================================================================

class TestLint(BaseBrainTestCase):
    """Tests for knowledge graph linting: orphans, dangling edges, empty summaries."""

    def test_lint_detects_orphan_node(self) -> None:
        self.run_cli("init")
        orphan = brain.Node(
            id="concept:orphan",
            type="concept",
            title="Orphan Concept",
            summary="Has no edges connected",
            status="active",
        )
        self.storage.append_node(orphan)

        res = self.run_cli("lint", "--json")
        self.assertNotEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertFalse(data["clean"])
        issue_types = [iss["type"] for iss in data["issues"]]
        self.assertIn("orphan_node", issue_types)

    def test_lint_detects_dangling_edge(self) -> None:
        self.run_cli("init")
        n1 = brain.Node(id="concept:valid", type="concept", title="Valid", summary="Valid node")
        self.storage.append_node(n1)

        dangling_edge = brain.Edge(src="concept:valid", dst="concept:ghost", type="depends_on")
        self.storage.append_edge(dangling_edge)

        res = self.run_cli("lint", "--json")
        self.assertNotEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        issue_types = [iss["type"] for iss in data["issues"]]
        self.assertIn("dangling_edge_dst", issue_types)

    def test_lint_detects_empty_summary_on_active_node(self) -> None:
        self.run_cli("init")
        n1 = brain.Node(id="concept:a", type="concept", title="Node A", summary="")
        n2 = brain.Node(id="concept:b", type="concept", title="Node B", summary="Good summary")
        edge = brain.Edge(src="concept:a", dst="concept:b", type="relates_to")

        self.storage.append_nodes([n1, n2])
        self.storage.append_edge(edge)

        res = self.run_cli("lint", "--json")
        self.assertNotEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        issue_types = [iss["type"] for iss in data["issues"]]
        self.assertIn("empty_summary", issue_types)

    def test_lint_clean_graph(self) -> None:
        self.run_cli("init", "--skip-bootstrap")
        n1 = brain.Node(id="concept:one", type="concept", title="Node One", summary="First concept summary")
        n2 = brain.Node(id="concept:two", type="concept", title="Node Two", summary="Second concept summary")
        edge = brain.Edge(src="concept:one", dst="concept:two", type="implements")

        self.storage.append_nodes([n1, n2])
        self.storage.append_edge(edge)

        res = self.run_cli("lint", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertTrue(data["clean"])
        self.assertEqual(data["issue_count"], 0)


# ============================================================================
# 13. v2.0 STORAGE, COMPACTION CLIFF & CACHE TESTS
# ============================================================================

class TestStorageAndLockingV2(BaseBrainTestCase):
    """Tests for v2.0 bloat-based compaction, .cache.json, and read-only lock handling."""

    def test_no_compaction_cliff_above_5000_unique_nodes(self) -> None:
        self.storage.ensure_brain_dir()
        base_nodes = [
            brain.Node(id=f"concept:u{i:04d}", type="concept", title=f"Unique {i}", summary=f"Desc {i}")
            for i in range(brain.COMPACT_THRESHOLD + 120)
        ]
        self.storage.append_nodes(base_nodes)
        lines_before = sum(1 for ln in self.storage.nodes_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        self.assertEqual(lines_before, brain.COMPACT_THRESHOLD + 120)

        # Updating 1 node 5 times should NOT trigger full compaction on every append
        for step in range(5):
            self.storage.append_node(
                brain.Node(id="concept:u0000", type="concept", title="Unique 0", summary=f"Updated {step}")
            )
        lines_after = sum(1 for ln in self.storage.nodes_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        self.assertEqual(lines_after, lines_before + 5)

    def test_auto_compacts_when_excess_duplicates_cross_threshold(self) -> None:
        self.storage.ensure_brain_dir()
        unique_count = 4000
        # Write 4000 unique + 1100 duplicate lines -> > 5000 lines AND >= 1000 excess
        records = [
            brain.Node(id=f"concept:n{i:04d}", type="concept", title=f"N{i}", summary="Base").to_dict()
            for i in range(unique_count)
        ] + [
            brain.Node(id="concept:n0000", type="concept", title="N0", summary=f"Dup {j}").to_dict()
            for j in range(1100)
        ]
        brain.atomic_write_jsonl(self.storage.nodes_path, records)

        # One more append triggers locked compaction
        self.storage.append_node(
            brain.Node(id="concept:n0001", type="concept", title="N1", summary="Final")
        )
        lines_after = sum(1 for ln in self.storage.nodes_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        self.assertEqual(lines_after, unique_count)

    def test_no_compaction_cliff_above_5000_unique_edges(self) -> None:
        self.storage.ensure_brain_dir()
        edges = [
            brain.Edge(src="n0", dst=f"n{i}", type="relates_to")
            for i in range(1, brain.COMPACT_THRESHOLD + 80)
        ]
        self.storage.append_edges(edges)
        lines_before = sum(1 for ln in self.storage.edges_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        self.storage.append_edge(brain.Edge(src="n0", dst="n1", type="relates_to", weight=0.5))
        lines_after = sum(1 for ln in self.storage.edges_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        self.assertEqual(lines_after, lines_before + 1)

    def test_cache_json_stores_graph_and_invalidates_on_external_jsonl_change(self) -> None:
        self.storage.ensure_brain_dir()
        n1 = brain.Node(id="file:a.py", type="file", title="a.py", path="a.py", summary="Mod A", symbols=["foo"])
        n2 = brain.Node(id="file:b.py", type="file", title="b.py", path="b.py", summary="Mod B", symbols=["bar"])
        e1 = brain.Edge(src="file:a.py", dst="file:b.py", type="imports")
        self.storage.append_nodes([n1, n2])
        self.storage.append_edge(e1)

        cache = self.storage.load_cache()
        self.assertIsNotNone(cache)
        # v2.0.1 lean metadata-only cache: zero full graph / BM25 bloat
        for heavy_key in ("nodes", "edges", "adj_out", "adj_in", "bm25"):
            self.assertNotIn(heavy_key, cache)
        for meta_key in ("nodes_sig", "nodes_raw_lines", "nodes_unique", "edges_sig", "edges_raw_lines", "edges_unique"):
            self.assertIn(meta_key, cache)
        self.assertEqual(cache["nodes_raw_lines"], 2)
        self.assertEqual(cache["nodes_unique"], 2)
        self.assertEqual(cache["edges_raw_lines"], 1)
        self.assertEqual(cache["edges_unique"], 1)

        # Updating existing node increments raw_lines in O(1) while preserving unique count
        self.storage.append_node(brain.Node(id="file:a.py", type="file", title="a.py", path="a.py", summary="Mod A2"))
        cache2 = self.storage.load_cache()
        self.assertEqual(cache2["nodes_raw_lines"], 3)
        self.assertEqual(cache2["nodes_unique"], 2)

        # External direct write to nodes.jsonl is immediately reflected by read_nodes()
        time.sleep(0.02)
        n3 = brain.Node(id="file:c.py", type="file", title="c.py", path="c.py", summary="External C")
        brain.atomic_write_jsonl(self.storage.nodes_path, [n1.to_dict(), n2.to_dict(), n3.to_dict()])
        loaded = self.storage.read_nodes()
        self.assertIn("file:c.py", loaded)

        # Read-only commands must never rewrite/recreate .cache.json
        self.storage.cache_path.unlink(missing_ok=True)
        self.run_cli("query", "External", "--json")
        self.run_cli("context", "file:a.py", "--json")
        self.run_cli("digest", "--json")
        self.run_cli("lint", "--json")
        self.assertFalse(self.storage.cache_path.exists())

    def test_pure_read_does_not_rewrite_lock_metadata(self) -> None:
        self.storage.ensure_brain_dir()
        self.storage.append_node(brain.Node(id="concept:x", type="concept", title="X", summary="X sum"))
        lock_text_before = self.storage.nodes_lock_path.read_text(encoding="utf-8")
        self.assertIn("released=1", lock_text_before)

        # Invalidate cache so read_nodes acquires shared lock and parses JSONL
        self.storage.cache_path.unlink(missing_ok=True)
        nodes = self.storage.read_nodes()
        self.assertIn("concept:x", nodes)
        lock_text_after = self.storage.nodes_lock_path.read_text(encoding="utf-8")
        self.assertEqual(lock_text_before, lock_text_after)

    def test_doctor_clean_after_write_lock_release_and_no_unbound_local(self) -> None:
        self.run_cli("init", "--skip-bootstrap")
        self.storage.append_node(brain.Node(id="concept:ok", type="concept", title="OK", summary="Fine"))
        res = self.run_cli("doctor", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertTrue(data["healthy"])

        # Unreadable/directory path check should not raise UnboundLocalError
        bad_dir = self.storage.edges_path
        if bad_dir.exists():
            bad_dir.unlink()
        bad_dir.mkdir()
        try:
            res2 = self.run_cli("doctor", "--json")
            data2 = json.loads(res2.stdout)
            self.assertFalse(data2["healthy"])
            self.assertIn("jsonl_syntax", [i["check"] for i in data2["issues"]])
        finally:
            bad_dir.rmdir()


# ============================================================================
# 14. v2.0 SCAN, SYNC & GITIGNORE TESTS
# ============================================================================

class TestScanSyncGitIgnoreV2(BaseBrainTestCase):
    """Tests for incremental diff scan, stat-cached sync, resurrection, and deep gitignore."""

    def test_repeat_scan_zero_bloat_and_prunes_removed_imports(self) -> None:
        self.create_file("mod_a.py", '"""Mod A."""\nA = 1\n')
        self.create_file("mod_b.py", '"""Mod B."""\nB = 2\n')
        main_f = self.create_file("main.py", '"""Main."""\nimport mod_a\nimport mod_b\n')

        self.run_cli("init", "--skip-bootstrap")
        res1 = self.run_cli("scan", "--json")
        self.assertEqual(res1.returncode, 0)
        nodes_lines_1 = sum(1 for ln in self.storage.nodes_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        edges_lines_1 = sum(1 for ln in self.storage.edges_path.read_text(encoding="utf-8").splitlines() if ln.strip())

        # Repeat scan with zero changes must append 0 lines
        res2 = self.run_cli("scan", "--json")
        self.assertEqual(res2.returncode, 0)
        nodes_lines_2 = sum(1 for ln in self.storage.nodes_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        edges_lines_2 = sum(1 for ln in self.storage.edges_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        self.assertEqual(nodes_lines_1, nodes_lines_2)
        self.assertEqual(edges_lines_1, edges_lines_2)

        # Remove mod_a import and re-scan -> mod_a edge must be pruned
        time.sleep(0.03)
        main_f.write_text('"""Main."""\nimport mod_b\n', encoding="utf-8")
        self.run_cli("scan", "--json")
        active_edges = {(e.src, e.dst) for e in self.storage.read_edges() if e.type == "imports"}
        self.assertNotIn(("file:main.py", "file:mod_a.py"), active_edges)
        self.assertIn(("file:main.py", "file:mod_b.py"), active_edges)

    def test_scan_marks_deleted_files_superseded(self) -> None:
        target = self.create_file("temp_mod.py", '"""Temp."""\nX = 1\n')
        self.run_cli("init", "--skip-bootstrap")
        self.run_cli("scan")
        target.unlink()
        self.run_cli("scan")
        nodes = self.storage.read_nodes()
        self.assertEqual(nodes["file:temp_mod.py"].status, "superseded")

    def test_sync_resurrects_deleted_file_and_extracts_imports_and_summary(self) -> None:
        self.create_file("core.py", '"""Core helpers."""\nCORE = 1\n')
        target = self.create_file("worker.py", '"""Initial worker."""\nimport core\n')
        self.run_cli("init", "--skip-bootstrap")
        self.run_cli("scan")

        # Delete -> sync marks superseded
        target.unlink()
        res_del = json.loads(self.run_cli("sync", "--json").stdout)
        self.assertIn("worker.py", res_del["deleted"])
        self.assertEqual(self.storage.read_nodes()["file:worker.py"].status, "superseded")

        # Recreate -> sync resurrects under `new` with needs_summary=True, clean summary, and imports
        self.create_file("worker.py", '"""Initial worker."""\nimport core\n')
        res_res = json.loads(self.run_cli("sync", "--json").stdout)
        self.assertIn("worker.py", res_res["new"])
        node = self.storage.read_nodes()["file:worker.py"]
        self.assertEqual(node.status, "active")
        self.assertTrue(node.needs_summary)
        self.assertEqual(node.summary, "Initial worker.")
        imps = [e.dst for e in self.storage.read_edges() if e.src == "file:worker.py" and e.type == "imports"]
        self.assertIn("file:core.py", imps)

    def test_gitignore_deep_defaults_nested_gitignore_and_bundle_js_kept(self) -> None:
        self.create_file("src/app.js", "console.log('ok');\n")
        self.create_file("frontend/bundle.js", "/* must not be ignored */\n")
        self.create_file("packages/web/node_modules/pkg/index.js", "ignored\n")
        self.create_file("sub/.test_tmp/junk.py", "ignored\n")
        self.create_file("sub/.venv/lib/site.py", "ignored\n")
        self.create_file("dist/app.min.js", "ignored\n")
        self.create_file("dist/app.js.map", "ignored\n")
        self.create_file("package-lock.json", "{}\n")
        self.create_file("sub/.gitignore", "*.secret\n[!a].txt\n")
        self.create_file("sub/keys.secret", "secret\n")
        self.create_file("sub/b.txt", "ignored by [!a]\n")
        self.create_file("sub/a.txt", "kept\n")

        matcher = brain.GitIgnoreMatcher(self.project_root, extra_globs=brain.DEFAULT_IGNORE_GLOBS)
        walked = {p.relative_to(self.project_root).as_posix() for p in matcher.walk_project_files()}

        self.assertIn("src/app.js", walked)
        self.assertIn("frontend/bundle.js", walked)
        self.assertIn("sub/a.txt", walked)
        self.assertNotIn("packages/web/node_modules/pkg/index.js", walked)
        self.assertNotIn("sub/.test_tmp/junk.py", walked)
        self.assertNotIn("sub/.venv/lib/site.py", walked)
        self.assertNotIn("dist/app.min.js", walked)
        self.assertNotIn("dist/app.js.map", walked)
        self.assertNotIn("package-lock.json", walked)
        self.assertNotIn("sub/keys.secret", walked)
        self.assertNotIn("sub/b.txt", walked)

    def test_dir_only_gitignore_rule_on_direct_file_path(self) -> None:
        rule = brain.GitIgnoreRule("build/")
        self.assertTrue(rule.matches("build", is_dir=True))
        self.assertTrue(rule.matches("build/out.js", is_dir=False))
        self.assertFalse(rule.matches("build", is_dir=False))

    def test_mjs_cjs_htm_language_gate_and_binary_skip(self) -> None:
        self.create_file("lib.mjs", "export const x = 1;\n")
        self.create_file("util.cjs", "module.exports = {};\n")
        entry = self.create_file("entry.mjs", "import { x } from './lib.mjs';\nconst u = require('./util.cjs');\n")
        self.create_file("styles.css", "body {}\n")
        page = self.create_file("index.htm", '<link rel="stylesheet" href="styles.css">\n')
        img = self.create_file("logo.png", "not-actually-text")

        cfg = brain.BrainConfig()
        self.assertEqual(brain.extract_file_imports(entry, self.project_root, cfg), ["file:lib.mjs", "file:util.cjs"])
        self.assertEqual(brain.extract_file_imports(page, self.project_root, cfg), ["file:styles.css"])
        self.assertTrue(brain.is_binary_file(img))

        cfg.languages["js"] = False
        self.assertEqual(brain.extract_file_imports(entry, self.project_root, cfg), [])


# ============================================================================
# 15. v2.0 GO, RUST, JAVA, C# PARSERS & SYMBOL EXTRACTION TESTS
# ============================================================================

class TestParsersAndSymbolsV2(BaseBrainTestCase):
    """Tests for Go, Rust, Java, C# import extractors and multi-language symbol extraction."""

    def test_go_import_extractor_and_symbols(self) -> None:
        self.create_file("go.mod", "module example.com/platform\n\ngo 1.22\n")
        self.create_file("pkg/auth/jwt.go", "package auth\n\ntype JwtVerifier struct{}\nfunc VerifyToken(s string) bool { return true }\n")
        handler = self.create_file(
            "cmd/api/main.go",
            'package main\n\nimport (\n\t"fmt"\n\t"example.com/platform/pkg/auth"\n)\n\nfunc ServeHttp() {}\n',
        )
        cfg = brain.BrainConfig()
        imps = brain.extract_file_imports(handler, self.project_root, cfg)
        self.assertEqual(imps, ["file:pkg/auth/jwt.go"])
        syms = brain.extract_file_symbols(self.project_root / "pkg/auth/jwt.go")
        self.assertIn("JwtVerifier", syms)
        self.assertIn("VerifyToken", syms)

    def test_rust_import_extractor_and_symbols(self) -> None:
        self.create_file("Cargo.toml", '[package]\nname = "demo"\n')
        self.create_file("src/auth/mod.rs", "pub struct TokenGuard;\npub fn validate_claims() -> bool { true }\n")
        lib = self.create_file("src/lib.rs", "mod auth;\nuse crate::auth::validate_claims;\npub fn boot() {}\n")
        cfg = brain.BrainConfig()
        imps = brain.extract_file_imports(lib, self.project_root, cfg)
        self.assertEqual(imps, ["file:src/auth/mod.rs"])
        syms = brain.extract_file_symbols(self.project_root / "src/auth/mod.rs")
        self.assertIn("TokenGuard", syms)
        self.assertIn("validate_claims", syms)

    def test_java_import_extractor_and_symbols(self) -> None:
        svc = self.create_file(
            "src/main/java/com/acme/auth/JwtService.java",
            "package com.acme.auth;\npublic class JwtService {\n  public boolean verifyToken(String t) { return true; }\n}\n",
        )
        ctrl = self.create_file(
            "src/main/java/com/acme/api/AuthController.java",
            "package com.acme.api;\nimport java.util.List;\nimport com.acme.auth.JwtService;\npublic class AuthController {}\n",
        )
        cfg = brain.BrainConfig()
        imps = brain.extract_file_imports(ctrl, self.project_root, cfg)
        self.assertEqual(imps, ["file:src/main/java/com/acme/auth/JwtService.java"])
        syms = brain.extract_file_symbols(svc)
        self.assertIn("JwtService", syms)
        self.assertIn("verifyToken", syms)

    def test_csharp_import_extractor_and_symbols(self) -> None:
        repo = self.create_file(
            "src/MyApp/Billing/InvoiceRepo.cs",
            "namespace MyApp.Billing;\npublic class InvoiceRepo {\n  public int CountInvoices() { return 0; }\n}\n",
        )
        api = self.create_file(
            "src/MyApp/Api/BillingEndpoint.cs",
            "using System;\nusing MyApp.Billing;\npublic class BillingEndpoint {}\n",
        )
        cfg = brain.BrainConfig()
        imps = brain.extract_file_imports(api, self.project_root, cfg)
        self.assertEqual(imps, ["file:src/MyApp/Billing/InvoiceRepo.cs"])
        syms = brain.extract_file_symbols(repo)
        self.assertIn("InvoiceRepo", syms)
        self.assertIn("CountInvoices", syms)

    def test_symbol_extraction_python_jsts_md_manifest(self) -> None:
        py_f = self.create_file("svc.py", "ACCESS_TTL = 900\nclass OrderStateMachine:\n    def transition(self): pass\n")
        ts_f = self.create_file("jwt.ts", "export interface JwtClaims { sub: string; }\nexport function verifyJwtToken() {}\n")
        md_f = self.create_file("guide.md", "# Auth Architecture\n\n## Token Rotation\n")
        pkg_f = self.create_file("package.json", '{"name": "commerce-core", "scripts": {"test": "vitest"}}')

        self.assertIn("OrderStateMachine", brain.extract_file_symbols(py_f))
        self.assertIn("transition", brain.extract_file_symbols(py_f))
        self.assertIn("ACCESS_TTL", brain.extract_file_symbols(py_f))
        self.assertIn("JwtClaims", brain.extract_file_symbols(ts_f))
        self.assertIn("verifyJwtToken", brain.extract_file_symbols(ts_f))
        self.assertIn("Auth Architecture", brain.extract_file_symbols(md_f))
        self.assertIn("commerce-core", brain.extract_file_symbols(pkg_f))


# ============================================================================
# 16. v2.0 AUTO-SUMMARY, PROJECT DESCRIPTION & DIGEST TESTS
# ============================================================================

class TestSummaryAndDigestV2(BaseBrainTestCase):
    """Tests for clean auto-summaries, HTML-free README descriptions, and superseded digest filtering."""

    def test_generate_file_summary_avoids_boilerplate_and_html(self) -> None:
        f_py = self.create_file("future_mod.py", "# -*- coding: utf-8 -*-\nfrom __future__ import annotations\n\nclass BillingEngine:\n    pass\n")
        f_html = self.create_file("login.html", "<!DOCTYPE html>\n<html><head><title>Login Portal</title></head><body><h1>Sign In</h1></body></html>\n")
        f_php = self.create_file("bridge.php", "<?php\nfunction handle_webhook() { return true; }\n")
        f_json = self.create_file("config.json", '{\n  "timeoutMs": 3000,\n  "retries": 2\n}\n')
        f_readme = self.create_file(
            "README.md",
            '<p align="center">\n  <img src="hero.png" width="100%">\n</p>\n\n'
            '[![Build](https://img.shields.io/badge/build-ok-green)](https://ci.example.com)\n\n'
            '# DemoApp\n\nDemoApp provides distributed billing orchestration across services.\n',
        )

        s_py = brain.generate_file_summary(f_py)
        s_html = brain.generate_file_summary(f_html)
        s_php = brain.generate_file_summary(f_php)
        s_json = brain.generate_file_summary(f_json)
        s_desc = brain.infer_project_description(self.project_root)

        self.assertNotIn("coding:", s_py)
        self.assertNotIn("from __future__", s_py)
        self.assertIn("BillingEngine", s_py)
        self.assertFalse(s_html.lower().startswith("<!doctype"))
        self.assertIn("Login Portal", s_html)
        self.assertFalse(s_php.startswith("<?php"))
        self.assertIn("handle_webhook", s_php)
        self.assertNotEqual(s_json.strip(), "{")
        self.assertNotIn("<img", s_desc.lower())
        self.assertNotIn("<p", s_desc.lower())
        self.assertIn("distributed billing orchestration", s_desc)

    def test_digest_excludes_superseded_decisions_and_adds_open_bugs_and_health(self) -> None:
        self.run_cli("init", "--skip-bootstrap")
        d_old = brain.Node(id="decision:old", type="decision", title="Old SQLite", summary="Legacy DB", status="superseded")
        d_new = brain.Node(id="decision:new", type="decision", title="New Postgres", summary="Modern DB", status="active")
        b_open = brain.Node(id="bug:open1", type="bug", title="Pool Leak", summary="Connection leak on retry", status="active")
        f_dead = brain.Node(id="file:deleted.py", type="file", title="deleted.py", path="deleted.py", status="superseded", needs_summary=True)
        self.storage.append_nodes([d_old, d_new, b_open, f_dead])

        self.run_cli("digest")
        idx = self.storage.index_path.read_text(encoding="utf-8")
        self.assertIn("## Brain Health", idx)
        self.assertIn("## Open Bugs", idx)
        self.assertIn("Pool Leak", idx)
        self.assertIn("decision:new", idx)
        self.assertNotIn("decision:old", idx)
        self.assertNotIn("file:deleted.py", idx)

    def test_digest_caps_1000_stale_nodes_cleanly_within_budget(self) -> None:
        nodes = {
            f"file:m_{i:04d}.py": brain.Node(
                id=f"file:m_{i:04d}.py", type="file", title=f"m_{i:04d}.py",
                path=f"m_{i:04d}.py", summary=f"Summary {i}", status="stale", needs_summary=True,
            )
            for i in range(1000)
        }
        content = brain.generate_index_content(self.project_root, brain.BrainConfig(), nodes, [])
        self.assertLessEqual(len(content), brain.MAX_INDEX_CHARACTERS)
        self.assertIn("... and", content)

    def test_init_instruction_docs_have_clean_summary_and_needs_summary_false(self) -> None:
        self.create_file("src/app.py", '"""Main entrypoint."""\npass\n')
        res = self.run_cli("init", "--json")
        self.assertEqual(res.returncode, 0)
        nodes = self.storage.read_nodes()
        for doc_id in ("file:AGENTS.md", "file:GEMINI.md", "file:.github/copilot-instructions.md"):
            self.assertIn(doc_id, nodes)
            self.assertFalse(nodes[doc_id].needs_summary)
            self.assertTrue(bool(nodes[doc_id].summary))


# ============================================================================
# 17. v2.0 HYBRID BM25 RETRIEVAL & STRICT BUDGET TESTS
# ============================================================================

class TestQueryV2(BaseBrainTestCase):
    """Tests for identifier-aware BM25, hub damping, anti-substring traps, and strict budgets."""

    def test_symbol_and_camelcase_lookup(self) -> None:
        n1 = brain.Node(
            id="file:src/auth/jwt_verifier.ts", type="file", title="jwt_verifier.ts",
            path="src/auth/jwt_verifier.ts", summary="Token verification helper.",
            symbols=["verifyJwtToken", "JwtClaims"],
        )
        n2 = brain.Node(
            id="file:src/auth/session.ts", type="file", title="session.ts",
            path="src/auth/session.ts", summary="Session helper.",
            symbols=["createSession"],
        )
        engine = brain.GraphQueryEngine({n1.id: n1, n2.id: n2}, [])
        res = engine.query("verifyJwtToken")
        self.assertEqual(res[0][0].id, n1.id)

    def test_path_disambiguated_lookup(self) -> None:
        n_auth = brain.Node(id="file:src/auth/index.ts", type="file", title="index.ts", path="src/auth/index.ts", summary="Exports auth.")
        n_bill = brain.Node(id="file:src/billing/index.ts", type="file", title="index.ts", path="src/billing/index.ts", summary="Exports invoices.")
        engine = brain.GraphQueryEngine({n_auth.id: n_auth, n_bill.id: n_bill}, [])
        res = engine.query("billing index")
        self.assertEqual(res[0][0].id, n_bill.id)

    def test_no_substring_false_positives_and_stopword_filtering(self) -> None:
        n_real = brain.Node(id="file:src/auth/identity.py", type="file", title="identity.py", path="src/auth/identity.py", summary="Issues auth id claims.")
        n_trap1 = brain.Node(id="file:src/catalog/media_grid.tsx", type="file", title="media_grid.tsx", path="src/catalog/media_grid.tsx", summary="Responsive media grid layout.")
        n_trap2 = brain.Node(id="file:src/content/author.py", type="file", title="author.py", path="src/content/author.py", summary="Author profile bio.")
        n_trap3 = brain.Node(id="file:src/media/slideshow_networks.ts", type="file", title="slideshow_networks.ts", path="src/media/slideshow_networks.ts", summary="Carousel workflows across networks.")
        engine = brain.GraphQueryEngine(
            {n.id: n for n in (n_real, n_trap1, n_trap2, n_trap3)},
            [],
        )
        ids_id = [r[0].id for r in engine.query("id auth")]
        self.assertIn(n_real.id, ids_id)
        self.assertNotIn(n_trap1.id, ids_id)
        self.assertNotIn(n_trap2.id, ids_id)

        ids_sw = [r[0].id for r in engine.query("how auth works")]
        self.assertNotIn(n_trap3.id, ids_sw)

    def test_hub_degree_damping_prevents_utility_hijack(self) -> None:
        hub = brain.Node(id="file:src/shared/utils.ts", type="file", title="utils.ts", path="src/shared/utils.ts", summary="Generic string helpers.")
        nodes: Dict[str, brain.Node] = {hub.id: hub}
        edges: List[brain.Edge] = []
        for i in range(40):
            nid = f"file:src/checkout/mod_{i:02d}.ts"
            nodes[nid] = brain.Node(id=nid, type="file", title=f"mod_{i:02d}.ts", path=f"src/checkout/mod_{i:02d}.ts", summary="Checkout discount logic.")
            edges.append(brain.Edge(src=nid, dst=hub.id, type="imports"))

        engine = brain.GraphQueryEngine(nodes, edges)
        top3 = [r[0].id for r in engine.query("checkout discount", max_depth=1)[:3]]
        self.assertNotIn(hub.id, top3)

    def test_superseded_excluded_from_bfs_adjacency(self) -> None:
        seed = brain.Node(id="concept:seed", type="concept", title="SeedTarget", summary="Exact seed.")
        old = brain.Node(id="decision:old", type="decision", title="Old", summary="Old", status="superseded")
        isolated_via_old = brain.Node(id="concept:behind_old", type="concept", title="Hidden", summary="Connected only through superseded.")
        edges = [
            brain.Edge(src=seed.id, dst=old.id, type="relates_to"),
            brain.Edge(src=old.id, dst=isolated_via_old.id, type="relates_to"),
        ]
        engine = brain.GraphQueryEngine({seed.id: seed, old.id: old, isolated_via_old.id: isolated_via_old}, edges)
        ids = [r[0].id for r in engine.query("SeedTarget", max_depth=2)]
        self.assertEqual(ids, [seed.id])

    def test_strict_token_budget_enforcement_json_and_plain(self) -> None:
        self.run_cli("init", "--skip-bootstrap")
        hub = brain.Node(id="file:src/hub.py", type="file", title="hub.py", path="src/hub.py", summary="Auth hub core.", symbols=["verifyHub"])
        nodes_to_add = [hub]
        edges_to_add: List[brain.Edge] = []
        for i in range(60):
            nid = f"file:src/caller_{i:02d}.py"
            nodes_to_add.append(brain.Node(id=nid, type="file", title=f"caller_{i:02d}.py", path=f"src/caller_{i:02d}.py", summary="Auth caller module."))
            edges_to_add.append(brain.Edge(src=nid, dst=hub.id, type="imports"))
        self.storage.append_nodes(nodes_to_add)
        self.storage.append_edges(edges_to_add)

        for budget in (300, 500, 1500):
            res_j = self.run_cli("query", "Auth", "--depth", "1", "--budget", str(budget), "--json")
            self.assertEqual(res_j.returncode, 0)
            self.assertLessEqual(len(res_j.stdout.strip()), budget * 4)
            data = json.loads(res_j.stdout)
            self.assertIn("estimated_tokens", data["retrieval"])
            self.assertGreaterEqual(len(data["results"]), 1)

            res_p = self.run_cli("query", "Auth", "--depth", "1", "--budget", str(budget))
            self.assertEqual(res_p.returncode, 0)
            self.assertLessEqual(len(res_p.stdout.strip()), budget * 4)


# ============================================================================
# 18. v2.0 COMMANDS, VALIDATION, ERGONOMICS & SERVER API TESTS
# ============================================================================

class TestCommandsAndServerV2(BaseBrainTestCase):
    """Tests for wake, context, batch, resolve, lint --fix, CLI fixes, and /api/graph."""

    def test_init_cross_drive_relpath_fallback(self) -> None:
        ns = argparse.Namespace(root=str(self.project_root), dry_run=False, no_instruction_injection=False, skip_bootstrap=True, agent="all", json=False)
        with mock.patch("os.path.relpath", side_effect=ValueError("path is on mount 'C:', start on mount 'D:'")):
            with mock.patch.object(Path, "relative_to", side_effect=ValueError("not relative")):
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = brain.cmd_init(ns)
        self.assertEqual(rc, 0)
        self.assertTrue((self.project_root / ".brain" / "config.json").is_file())
        self.assertIn(".brain/.cache.json", (self.project_root / ".gitignore").read_text(encoding="utf-8"))

    def test_normalize_argv_preserves_flag_values(self) -> None:
        norm = brain._normalize_argv([
            "note", "--type", "task", "--title", "Handle --json flag",
            "--summary", "Parse --root safely", "--json",
        ])
        self.assertEqual(norm[0], "--json")
        parser = brain.build_cli_parser()
        args = parser.parse_args(norm)
        self.assertTrue(args.json)
        self.assertEqual(args.title, "Handle --json flag")
        self.assertEqual(args.summary, "Parse --root safely")

    def test_note_same_second_collision_tags_and_raw_link(self) -> None:
        self.create_file("src/app.py", '"""Main app."""\npass\n')
        self.run_cli("init", "--no-instruction-injection")

        r1 = json.loads(self.run_cli(
            "note", "--type", "task", "--title", "Audit Token Flow",
            "--summary", "First audit", "--link", "src/app.py:relates_to", "--tags", "auth,security", "--json",
        ).stdout)
        r2 = json.loads(self.run_cli(
            "note", "--type", "task", "--title", "Audit Token Flow",
            "--summary", "Second audit", "--link", "src/app.py:relates_to", "--json",
        ).stdout)
        self.assertNotEqual(r1["node"]["id"], r2["node"]["id"])
        self.assertEqual(r1["created_edges"][0]["dst"], "file:src/app.py")
        self.assertEqual(r1["node"]["tags"], ["auth", "security"])

        # Missing file: typo target fails cleanly
        bad = self.run_cli(
            "note", "--type", "decision", "--title", "Bad Link",
            "--summary", "Typo target", "--link", "file:does_not_exist_xyz.py:implements",
        )
        self.assertNotEqual(bad.returncode, 0)

    def test_touch_deleted_prefix_strip_and_import_diff(self) -> None:
        self.create_file("a.py", "A = 1\n")
        self.create_file("b.py", "B = 2\n")
        c = self.create_file("c.py", "import a\n")
        self.run_cli("init", "--no-instruction-injection")

        # Edit c.py imports from a -> b and pass file: prefix to touch
        c.write_text("import b\n", encoding="utf-8")
        res_t = json.loads(self.run_cli("touch", "file:c.py", "--summary", "Switched to b", "--tags", "core", "--json").stdout)
        self.assertEqual(res_t["node"]["id"], "file:c.py")
        self.assertEqual(res_t["node"]["tags"], ["core"])
        imps = [e.dst for e in self.storage.read_edges() if e.src == "file:c.py" and e.type == "imports"]
        self.assertEqual(imps, ["file:b.py"])

        # Delete c.py and run touch -> must mark superseded with sha1=None and prune imports
        c.unlink()
        res_d = json.loads(self.run_cli("touch", "c.py", "--summary", "Removed module", "--json").stdout)
        self.assertEqual(res_d["node"]["status"], "superseded")
        self.assertIsNone(res_d["node"]["sha1"])
        imps_after = [e.dst for e in self.storage.read_edges() if e.src == "file:c.py" and e.type == "imports"]
        self.assertEqual(imps_after, [])

        # Dotfiles and dot-directories (.github/...) must preserve leading dots on touch and --link
        self.create_file(".github/copilot-instructions.md", "# Copilot\n")
        res_dot = json.loads(self.run_cli(
            "touch", ".github/copilot-instructions.md",
            "--summary", "Copilot instructions", "--link", ".gitignore:relates_to", "--json",
        ).stdout)
        self.assertEqual(res_dot["node"]["id"], "file:.github/copilot-instructions.md")
        self.assertEqual(res_dot["created_edges"][0]["dst"], "file:.gitignore")

    def test_resolve_command(self) -> None:
        self.run_cli("init", "--no-instruction-injection", "--skip-bootstrap")
        t = json.loads(self.run_cli(
            "note", "--type", "task", "--title", "Fix pool", "--summary", "Open", "--json",
        ).stdout)
        tid = t["node"]["id"]
        r = json.loads(self.run_cli(
            "resolve", tid, "--status", "done", "--summary", "Fixed leak", "--json",
        ).stdout)
        self.assertEqual(r["previous_status"], "active")
        self.assertEqual(r["node"]["status"], "done")
        self.assertEqual(r["node"]["summary"], "Fixed leak")

    def test_wake_command_plain_and_json(self) -> None:
        self.create_file("src/auth.py", '"""Auth token verifier."""\ndef verify_token(): pass\n')
        self.run_cli("init", "--no-instruction-injection")
        self.run_cli("note", "--type", "bug", "--title", "Token bug", "--summary", "Bypass check", "--link", "file:src/auth.py:caused_by")

        self.create_file("src/extra.py", '"""Extra module."""\nX = 1\n')
        res_plain = self.run_cli("wake", "auth", "--budget", "1500")
        self.assertEqual(res_plain.returncode, 0)
        self.assertIn("# Project Brain Index", res_plain.stdout)
        self.assertIn("Token bug", res_plain.stdout)
        self.assertLessEqual(len(res_plain.stdout), 1500 * 4)

        self.create_file("src/extra2.py", '"""Extra 2."""\nY = 2\n')
        res_json = self.run_cli("wake", "auth", "--budget", "1500", "--json")
        self.assertEqual(res_json.returncode, 0)
        data = json.loads(res_json.stdout)
        self.assertIn("src/extra2.py", data["sync"]["new"])
        self.assertGreaterEqual(len(data["open_bugs"]), 1)
        self.assertLessEqual(len(res_json.stdout.strip()), 1500 * 4)

    def test_context_impact_command(self) -> None:
        self.create_file("core.py", '"""Core util."""\ndef core_fn(): pass\n')
        self.create_file("service.py", '"""Service."""\nfrom core import core_fn\n')
        self.create_file("tests/test_core.py", '"""Tests."""\nfrom core import core_fn\n')
        self.run_cli("init", "--no-instruction-injection")
        self.run_cli("note", "--type", "decision", "--title", "Core Contract", "--summary", "Stable API", "--link", "file:core.py:implements")

        res = self.run_cli("context", "core.py", "--depth", "2", "--budget", "1500", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertIn("file:service.py", data["downstream_dependents"])
        self.assertIn("file:tests/test_core.py", data["tests"])
        self.assertEqual(len(data["decisions"]), 1)

    def test_batch_command_file_and_stdin(self) -> None:
        self.create_file("a.py", "A = 1\n")
        self.create_file("b.py", "B = 2\n")
        self.run_cli("init", "--no-instruction-injection")
        t = json.loads(self.run_cli("note", "--type", "task", "--title", "T1", "--summary", "Pending", "--json").stdout)
        tid = t["node"]["id"]

        ops = [
            {"op": "touch", "path": "a.py", "summary": "Updated A"},
            {"op": "note", "type": "decision", "title": "Use A", "summary": "Decided A", "link": ["a.py:implements"]},
            {"op": "link", "src": "b.py", "dst": "a.py", "type": "depends_on"},
            {"op": "resolve", "id": tid, "status": "done", "summary": "Closed in batch"},
        ]
        batch_file = self.project_root / "ops.json"
        batch_file.write_text(json.dumps(ops), encoding="utf-8")
        res = self.run_cli("batch", "--input", str(batch_file), "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertEqual(data["applied"], 4)

        nodes = self.storage.read_nodes()
        self.assertEqual(nodes["file:a.py"].summary, "Updated A")
        self.assertEqual(nodes[tid].status, "done")
        edges = {(e.src, e.dst, e.type) for e in self.storage.read_edges()}
        self.assertIn(("file:b.py", "file:a.py", "depends_on"), edges)

        # Also test stdin JSONL batch via subprocess
        jsonl_ops = json.dumps({"op": "unlink", "src": "file:b.py", "dst": "file:a.py", "type": "depends_on"}) + "\n"
        proc = subprocess.run(
            [PYTHON_EXE, str(BRAIN_PY), "--root", str(self.project_root), "--json", "batch"],
            input=jsonl_ops,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0)
        edges_after = {(e.src, e.dst, e.type) for e in self.storage.read_edges()}
        self.assertNotIn(("file:b.py", "file:a.py", "depends_on"), edges_after)

    def test_lint_fix_repairs_dangling_duplicates_and_empty_summaries(self) -> None:
        self.create_file("a.py", '"""Module A."""\nA = 1\n')
        self.create_file("b.py", '"""Module B."""\nimport a\n')
        self.run_cli("init", "--no-instruction-injection")
        # Link generated .gitignore so it is not flagged as an unrelated orphan.
        self.run_cli("link", "file:.gitignore", "file:a.py", "--type", "relates_to")

        # Duplicate record, empty summary, and dangling edge
        self.storage.append_node(brain.Node(id="file:a.py", type="file", title="a.py", path="a.py", summary=""))
        self.storage.append_edge(brain.Edge(src="file:b.py", dst="file:ghost.py", type="imports"))

        res = self.run_cli("lint", "--fix", "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertTrue(data["clean"])
        self.assertGreaterEqual(data["fixed"]["pruned_dangling_edges"], 1)
        self.assertGreaterEqual(data["fixed"]["backfilled_summaries"], 1)

    def test_serve_api_graph_pagination_since_and_security(self) -> None:
        self.run_cli("init", "--no-instruction-injection", "--skip-bootstrap")
        nodes = [
            brain.Node(id=f"concept:n{i:03d}", type="concept", title=f"Node {i}", summary=f"Sum {i}")
            for i in range(130)
        ]
        # Cross-page edge from n005 (page 1) -> n120 (page 2 if limit=100)
        edges = [brain.Edge(src="concept:n005", dst="concept:n120", type="relates_to")]
        self.storage.append_nodes(nodes)
        self.storage.append_edges(edges)

        brain.BrainViewerHandler.storage = self.storage
        brain.BrainViewerHandler.skill_dir = brain.find_skill_dir()
        brain.BrainViewerHandler._graph_cache = None

        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), brain.BrainViewerHandler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            # 1. Default limit=500 returns all 130 nodes without 100 truncation
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/graph", timeout=5) as resp:
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                g_def = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(g_def["nodes"]), 130)
            self.assertFalse(g_def["has_more"])
            self.assertIsNone(g_def["next_offset"])

            # 2. Pagination preserves cross-page edge on src page
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/graph?limit=100&offset=0", timeout=5) as resp:
                g_p1 = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(g_p1["nodes"]), 100)
            self.assertTrue(g_p1["has_more"])
            self.assertEqual(g_p1["next_offset"], 100)
            self.assertEqual(len(g_p1["edges"]), 1)

            # 3. Future epoch_ms ?since= returns 0 nodes (fixes ISO vs epoch comparison bug)
            future_ms = int((time.time() + 86400) * 1000)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/graph?since={future_ms}", timeout=5) as resp:
                g_fut = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(g_fut["nodes"], [])
            self.assertEqual(g_fut["edges"], [])

            # 4. Incremental ?since= includes newly unlinked deleted_edges
            since_before_unlink = g_def["timestamp"]
            time.sleep(0.02)
            self.storage.append_edge(brain.Edge(src="concept:n005", dst="concept:n120", type="relates_to", weight=0.0, deleted=True))
            q_since = urllib.parse.quote(since_before_unlink)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/graph?since={q_since}", timeout=5) as resp:
                g_inc = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(g_inc["deleted_edges"]), 1)
            self.assertEqual(g_inc["deleted_edges"][0]["src"], "concept:n005")
        finally:
            httpd.shutdown()
            httpd.server_close()

        # Verify EMBEDDED_VIEWER_HTML avoids innerHTML XSS interpolation
        self.assertNotIn(".innerHTML", brain.EMBEDDED_VIEWER_HTML)
        self.assertIn("textContent", brain.EMBEDDED_VIEWER_HTML)

    def test_known_files_cached_import_resolution(self) -> None:
        self.create_file("dep.py", "X = 1\n")
        app = self.create_file("app.py", "import dep\n")
        self.create_file("ui.ts", "export const U = 1;\n")
        idx = self.create_file("index.ts", "import { U } from './ui';\n")
        known = {"dep.py", "app.py", "ui.ts", "index.ts"}
        self.assertEqual(brain.PythonImportExtractor.extract(app, self.project_root, known_files=known), ["file:dep.py"])
        self.assertEqual(brain.JsTsImportExtractor.extract(idx, self.project_root, known_files=known), ["file:ui.ts"])

    def test_sync_stat_cache_populates_and_catches_same_size_edit(self) -> None:
        f = self.create_file("cfg.py", "VAL = 1\n")
        self.run_cli("init", "--no-instruction-injection")
        self.run_cli("sync")
        cache = self.storage.load_cache()
        self.assertIsNotNone(cache)
        self.assertIn("cfg.py", cache.get("file_stats", {}))

        time.sleep(0.03)
        f.write_text("VAL = 2\n", encoding="utf-8")
        res = json.loads(self.run_cli("sync", "--json").stdout)
        self.assertIn("cfg.py", res["stale"])

    def test_should_skip_huge_and_binary_files(self) -> None:
        big = self.create_file("dump.log", "x")
        self.assertTrue(brain.should_skip_source_file(big, size=brain.MAX_TEXT_FILE_BYTES + 1))
        self.assertTrue(brain.should_skip_source_file(self.create_file("pic.jpg", "abc")))

    def test_query_edge_prioritization_and_deterministic_order(self) -> None:
        hub = brain.Node(id="file:target.py", type="file", title="target.py", path="target.py", summary="Target file")
        imp_n = brain.Node(id="file:imp.py", type="file", title="imp.py", path="imp.py", summary="Imp")
        bug_n = brain.Node(id="bug:1", type="bug", title="Crash bug", summary="Bug on target")
        nodes = {hub.id: hub, imp_n.id: imp_n, bug_n.id: bug_n}
        edges = [
            brain.Edge(src=hub.id, dst=imp_n.id, type="imports"),
            brain.Edge(src=bug_n.id, dst=hub.id, type="caused_by"),
        ]
        engine = brain.GraphQueryEngine(nodes, edges)
        res1 = engine.query("file:target.py", token_budget=200)
        res2 = engine.query("file:target.py", token_budget=200)
        self.assertEqual([r[0].id for r in res1], [r[0].id for r in res2])
        if res1[0][2]:
            self.assertEqual(res1[0][2][0].type, "caused_by")

    def test_query_snake_case_compound_vs_subtoken_damping(self) -> None:
        target = brain.Node(
            id="file:src/billing/payout.py", type="file", title="payout.py", path="src/billing/payout.py",
            summary="Handles instant payout.", symbols=["check_capture_override"],
        )
        neighbor = brain.Node(
            id="file:src/ledger/settlement.py", type="file", title="settlement.py", path="src/ledger/settlement.py",
            summary="Commits ledger outbox entry.", symbols=["apply_idempotent_entry"],
        )
        noise = brain.Node(
            id="file:src/auth/mfa.py", type="file", title="mfa.py", path="src/auth/mfa.py",
            summary="MFA verification.", symbols=["run_check"],
        )
        edge = brain.Edge(src=target.id, dst=neighbor.id, type="imports")
        engine = brain.GraphQueryEngine({target.id: target, neighbor.id: neighbor, noise.id: noise}, [edge])
        ids = [r[0].id for r in engine.query("check_capture_override payout", max_depth=1)]
        self.assertEqual(ids[0], target.id)
        self.assertLess(ids.index(neighbor.id), ids.index(noise.id))

    def test_context_alias_impact_and_budget_cap(self) -> None:
        self.create_file("base.py", '"""Base."""\nX = 1\n')
        self.create_file("user.py", '"""User."""\nimport base\n')
        self.run_cli("init", "--no-instruction-injection")
        res = self.run_cli("impact", "base.py", "--budget", "300")
        self.assertEqual(res.returncode, 0)
        self.assertIn("user.py", res.stdout)
        self.assertLessEqual(len(res.stdout), 300 * 4)

    def test_wake_alias_brief_without_query(self) -> None:
        self.create_file("main.py", '"""Main."""\npass\n')
        self.run_cli("init", "--no-instruction-injection")
        res = self.run_cli("brief", "--budget", "1200")
        self.assertEqual(res.returncode, 0)
        self.assertIn("# Project Brain Index", res.stdout)
        self.assertLessEqual(len(res.stdout), 1200 * 4)

    def test_batch_atomic_rollback_on_validation_error(self) -> None:
        self.create_file("ok.py", "X = 1\n")
        self.run_cli("init", "--no-instruction-injection")
        ops = [
            {"op": "touch", "path": "ok.py", "summary": "Should rollback"},
            {"op": "resolve", "id": "task:nonexistent-999", "status": "done"},
        ]
        bf = self.project_root / "bad_batch.json"
        bf.write_text(json.dumps(ops), encoding="utf-8")
        res = self.run_cli("batch", "--file", str(bf))
        self.assertNotEqual(res.returncode, 0)
        self.assertNotEqual(self.storage.read_nodes()["file:ok.py"].summary, "Should rollback")

    def test_default_agent_block_matches_asset_file_byte_for_byte(self) -> None:
        asset_path = BRAIN_PY.parent.parent / "assets" / "agent-block.md"
        asset_text = asset_path.read_text(encoding="utf-8").strip()
        self.assertEqual(brain.DEFAULT_AGENT_BLOCK.strip(), asset_text)

    def test_serve_api_graph_epoch_seconds_node_filter_and_stats(self) -> None:
        self.run_cli("init", "--no-instruction-injection", "--skip-bootstrap")
        n1 = brain.Node(id="concept:a", type="concept", title="A", summary="Node A")
        n2 = brain.Node(id="concept:b", type="concept", title="B", summary="Node B")
        n3 = brain.Node(id="concept:c", type="concept", title="C", summary="Node C")
        self.storage.append_nodes([n1, n2, n3])
        self.storage.append_edge(brain.Edge(src="concept:a", dst="concept:b", type="relates_to"))

        brain.BrainViewerHandler.storage = self.storage
        brain.BrainViewerHandler.skill_dir = brain.find_skill_dir()
        brain.BrainViewerHandler._graph_cache = None

        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), brain.BrainViewerHandler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            future_sec = int(time.time() + 3600)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/graph?since={future_sec}", timeout=5) as resp:
                g_sec = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(g_sec["nodes"], [])

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/graph?node_id=concept:a&depth=1", timeout=5) as resp:
                g_sub = json.loads(resp.read().decode("utf-8"))
            self.assertEqual({n["id"] for n in g_sub["nodes"]}, {"concept:a", "concept:b"})

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/stats", timeout=5) as resp:
                stats = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(stats["total_nodes"], 3)
            self.assertEqual(stats["total_edges"], 1)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_exact_id_fast_path_and_structural_tie_breaker(self) -> None:
        seed = brain.Node(
            id="file:core/service.py", type="file", title="service.py",
            path="core/service.py", summary="Core service handler.", symbols=["run_service"],
        )
        hop1 = brain.Node(id="file:core/repo.py", type="file", title="repo.py", path="core/repo.py", summary="Repository")
        hop2 = brain.Node(id="file:core/db.py", type="file", title="db.py", path="core/db.py", summary="Database driver")
        noise = {
            f"file:filler/f{i}.py": brain.Node(
                id=f"file:filler/f{i}.py", type="file", title=f"f{i}.py",
                path=f"filler/f{i}.py", summary="Unrelated filler service module",
            )
            for i in range(40)
        }
        nodes = {seed.id: seed, hop1.id: hop1, hop2.id: hop2, **noise}
        edges = [
            brain.Edge(src=seed.id, dst=hop1.id, type="imports"),
            brain.Edge(src=hop1.id, dst=hop2.id, type="imports"),
        ]
        engine = brain.GraphQueryEngine(nodes, edges)
        results = engine.query("FILE:core/service.py", max_depth=None)
        res_ids = [r[0].id for r in results]
        self.assertEqual(res_ids[0], seed.id)
        self.assertIn(hop1.id, res_ids)
        self.assertNotIn(hop2.id, res_ids)
        self.assertEqual(engine.last_depth, 1)
        # Exact-ID fast path must only tokenize seed + 1-hop neighbors, not all 40+ unrelated nodes
        self.assertEqual(set(engine._field_cache.keys()), {seed.id, hop1.id})

        # Gentle structural tie-breaker prefers rich module with symbols + edge over bare filler
        bare = brain.Node(id="file:aaa_bare.py", type="file", title="Widget Alpha", path="aaa_bare.py", summary="Handles widget processing")
        rich = brain.Node(
            id="file:zzz_rich.py", type="file", title="Widget Alpha", path="zzz_rich.py",
            summary="Handles widget processing", symbols=["process_widget"],
        )
        dep = brain.Node(id="file:dep.py", type="file", title="dep.py", path="dep.py", summary="Dep")
        tie_engine = brain.GraphQueryEngine(
            {bare.id: bare, rich.id: rich, dep.id: dep},
            [brain.Edge(src=rich.id, dst=dep.id, type="imports")],
        )
        tie_res = tie_engine.query("Widget Alpha", max_depth=1)
        self.assertEqual(tie_res[0][0].id, rich.id)

    def test_lint_exempts_non_code_orphans_but_catches_code_and_concept_orphans(self) -> None:
        self.run_cli("init", "--skip-bootstrap")
        non_code_paths = [
            "docs/guide.md", "notes.txt", "README.rst", "package.json", "ci.yml",
            "config.yaml", "pyproject.toml", "settings.ini", "app.cfg", "nginx.conf",
            "app.env", "data.csv", "schema.sql", "styles.css", "theme.scss",
            "base.less", "logo.svg", "manifest.xml", "custom.lock", ".gitignore",
            ".editorconfig", "LICENSE", "Makefile", "Dockerfile",
            "AGENTS.md", "GEMINI.md", ".github/copilot-instructions.md",
        ]
        nodes = [
            brain.Node(
                id=f"file:{p}", type="file", title=Path(p).name,
                path=p, summary=f"Standalone non-code file {p}",
            )
            for p in non_code_paths
        ]
        self.storage.append_nodes(nodes)
        res_clean = self.run_cli("lint", "--json")
        self.assertEqual(res_clean.returncode, 0, res_clean.stdout)
        self.assertTrue(json.loads(res_clean.stdout)["clean"])

        # Code files and non-file concepts must still trigger orphan_node
        self.storage.append_nodes([
            brain.Node(id="file:src/orphan.py", type="file", title="orphan.py", path="src/orphan.py", summary="Orphan Python file"),
            brain.Node(id="concept:isolated", type="concept", title="Isolated Concept", summary="Unlinked concept"),
        ])
        res_dirty = self.run_cli("lint", "--json")
        self.assertNotEqual(res_dirty.returncode, 0)
        orphan_ids = {iss["id"] for iss in json.loads(res_dirty.stdout)["issues"] if iss["type"] == "orphan_node"}
        self.assertEqual(orphan_ids, {"file:src/orphan.py", "concept:isolated"})

    def test_lint_caps_per_issue_type_unless_verbose_and_compact_cli_text(self) -> None:
        self.run_cli("init", "--no-instruction-injection", "--skip-bootstrap")
        orphans = [
            brain.Node(
                id=f"file:src/m{i:02d}.py", type="file", title=f"m{i:02d}.py",
                path=f"src/m{i:02d}.py", summary=f"Module {i}", symbols=[f"fn_{i:02d}"],
            )
            for i in range(15)
        ]
        self.storage.append_nodes(orphans)

        res_capped = self.run_cli("lint")
        self.assertNotEqual(res_capped.returncode, 0)
        self.assertNotIn("====", res_capped.stdout)
        self.assertIn("and 5 more (use --json or --verbose)", res_capped.stdout)
        self.assertEqual(res_capped.stdout.count("[orphan_node]"), 10)

        res_verb = self.run_cli("lint", "--verbose")
        self.assertEqual(res_verb.stdout.count("[orphan_node]"), 15)
        self.assertNotIn("and 5 more", res_verb.stdout)

        # Compact plain-text query & context omit ==== lines and include key signals
        res_q = self.run_cli("query", "fn_00", "--budget", "300")
        self.assertEqual(res_q.returncode, 0)
        self.assertNotIn("====", res_q.stdout)
        self.assertIn("syms:fn_00", res_q.stdout)
        self.assertLessEqual(len(res_q.stdout.strip()), 300 * 4)

        res_ctx = self.run_cli("context", "src/m00.py", "--budget", "300")
        self.assertEqual(res_ctx.returncode, 0)
        self.assertNotIn("====", res_ctx.stdout)
        self.assertIn("Syms: fn_00", res_ctx.stdout)
        self.assertLessEqual(len(res_ctx.stdout.strip()), 300 * 4)


# ============================================================================
# MAIN ENTRYPOINT
# ============================================================================

if __name__ == "__main__":
    unittest.main()
