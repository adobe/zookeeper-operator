"""Updater safety contracts, independent of current dependency/release pins."""

import contextlib
import importlib.util
import io
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("update_deps", ROOT / "update-deps.py")
updater = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(updater)


class UpdateDepsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # Synthetic versions deliberately differ across a minor-version boundary.
        self.files = {
            "go.mod": "module example.org/app\n\ngo 1.20.0\nrequire example.org/dep v1.0.0\n",
            "tools/go.mod": "module example.org/tools\n\ngo 1.20.0\ntool example.org/tool\n",
            "go.sum": "unchanged application checksums\n",
            "tools/go.sum": "unchanged tool checksums\n",
            "Dockerfile": "ARG GO_VERSION=1.20\nFROM golang:${GO_VERSION}-alpine\n",
            "build/Dockerfile": "ARG GO_VERSION=1.20\nFROM golang:${GO_VERSION}\n",
            "vendor/dep/go.mod": "go 1.20.0\n",
            ".worktrees/other/go.mod": "go 1.20.0\n",
        }
        for name, text in self.files.items():
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        cwd = Path.cwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.root)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def snapshot(self):
        return {name: Path(name).read_text() for name in self.files}

    def select_go(self, release="go1.21.2"):
        pins = updater.BuildPins()
        # Mock only release lookup; file discovery, validation and edits are real.
        with patch.object(updater, "output", return_value=release):
            updater.update_go(pins)
        return pins

    def test_only_go_directives_and_builder_fallbacks_change(self):
        expected = dict(self.files)
        for name in ("go.mod", "tools/go.mod"):
            expected[name] = expected[name].replace("go 1.20.0", "go 1.21.2")
        for name in ("Dockerfile", "build/Dockerfile"):
            expected[name] = expected[name].replace("GO_VERSION=1.20", "GO_VERSION=1.21")
        for _ in range(2):  # Re-running the updater must be a no-op.
            self.select_go().write()
            self.assertEqual(self.snapshot(), expected)

    def test_invalid_or_older_releases_leave_files_untouched(self):
        for release in ("", "go1.21rc1", "go1.21", "go1.19.9"):
            with self.subTest(release=release), self.assertRaises(ValueError):
                self.select_go(release)
            self.assertEqual(self.snapshot(), self.files)
        # A newer tools module must not be silently downgraded either.
        Path("tools/go.mod").write_text("module example.org/tools\n\ngo 1.22.0\n")
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.select_go()
        self.assertEqual(self.snapshot(), before)

    def test_missing_directives_do_not_apply_partial_edits(self):
        for name in ("go.mod", "tools/go.mod"):
            with self.subTest(name=name):
                Path(name).write_text("module example.org/missing\n")
                before = self.snapshot()
                with self.assertRaises(ValueError):
                    self.select_go()
                self.assertEqual(self.snapshot(), before)
                Path(name).write_text(self.files[name])

    def test_pr_pathspecs_include_every_updated_file(self):
        workflow = (ROOT / ".github/workflows/update-dependencies.yaml").read_text()
        blocks = re.findall(r"(?m)^([ \t]+)add-paths: \|\n((?:\1[ \t]+[^\n]*\n)+)", workflow)
        self.assertEqual(len(blocks), 1, "Expected one dependency PR path list")
        paths = [line.strip() for line in blocks[0][1].splitlines() if line.strip()]
        subprocess.run(["git", "-c", "init.templateDir=", "init", "--quiet"], check=True)
        subprocess.run(["git", "add", "--force", "."], check=True)
        # Use Git's pathspec engine, not shell/Python glob semantics. No commit needed.
        included = subprocess.check_output(
            ["git", "ls-files", "-z", "--", *paths], text=True,
        ).split("\0")
        changed = self.select_go().files
        self.assertTrue(set(changed) <= set(included),
                        f"Dependency PR would omit: {sorted(set(changed) - set(included))}")


if __name__ == "__main__":
    unittest.main()
