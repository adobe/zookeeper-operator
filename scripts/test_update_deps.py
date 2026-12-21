import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
# Keep starting pins independent of files changed by the dependency updater.
FIXTURES = {
    "go.mod": (
        "module example.org/test\n\ngo 1.25.0\n\n"
        "require (\n"
        "\tk8s.io/api v0.37.3\n"
        "\tsigs.k8s.io/controller-runtime v0.25.3\n"
        ")\n"
    ),
    "go.sum": "example.org/dependency v1.0.0 h1:unchanged\n",
    "Dockerfile": (
        "ARG GO_VERSION=1.25\n"
        "FROM golang:${GO_VERSION}-alpine3.24 AS builder\n"
        "FROM gcr.io/distroless/static-debian12:nonroot@sha256:" + "0" * 64 + "\n"
    ),
    "Makefile": (
        "ENVTEST_K8S_VERSION = 1.34.1\n"
    ),
    ".github/workflows/ci.yaml": (
        "- uses: azure/setup-helm@v4\n"
        "  with:\n"
        "    version: v4.0.0\n"
    ),
    ".github/workflows/release.yml": (
        "- uses: azure/setup-helm@v4\n"
        "  with:\n"
        "    version: v4.0.0\n"
    ),
    ".github/actions/helm-check/action.yml": (
        "- uses: azure/setup-helm@v4\n"
        "  with:\n"
        "    version: v4.0.0\n"
    ),
    "tools/go.mod": (
        "module example.org/tools\n\ngo 1.25.0\n\n"
        "tool sigs.k8s.io/kind\n"
    ),
    "tools/go.sum": "unchanged tool checksums\n",
    "docker/zu/build.gradle.kts": (
        'val zookeeperVersion = "3.9.7"\n'
        'implementation("ch.qos.logback:logback-classic:1.6.8")\n'
    ),
    "tools/images/actionlint/Dockerfile": "FROM rhysd/actionlint:1.7.12\n",
    "tools/images/kubeconform/Dockerfile": "FROM ghcr.io/yannh/kubeconform:v0.8.0\n",
    "extra/submod/go.mod": "module example.org/submod\n\ngo 1.25.0\n",
    ".worktrees/ignored/go.mod": "module example.org/ignored\n\ngo 1.25.0\n",
    "vendor/ignored/go.mod": "module example.org/vendor\n\ngo 1.25.0\n",
    ".github/workflows/e2e.yaml": (
        '- kubernetes: "1.34"\n'
        "  node_image: kindest/node:v1.34.1@sha256:" + "0" * 64 + "\n"
    ),
    ".github/workflows/kind-smoke.yaml": (
        "image: kindest/node:v1.34.1@sha256:" + "0" * 64 + "\n"
    ),
}

KUBERNETES_RELEASES = """\
schedules:
- release: "1.37"
  releaseDate: "2998-08-26"
  endOfLifeDate: "2999-06-28"
- release: "1.36"
  releaseDate: "2000-04-22"
  endOfLifeDate: "2999-06-28"
- release: "1.35"
  releaseDate: "2000-03-22"
  maintenanceModeStartDate: "2000-08-28"
  endOfLifeDate: "2999-02-28"
- release: "1.34"
  releaseDate: "1999-08-27"
  endOfLifeDate: "2000-10-27"
"""

ZOOKEEPER_BINARY_LINK = '<a href="apache-zookeeper-3.10.2-bin.tar.gz">Binary</a>\n'
ZOOKEEPER_STABLE_INDEX = ZOOKEEPER_BINARY_LINK + (
    '<a href="/zookeeper/">Parent Directory</a>\n'
    '<a href="apache-zookeeper-3.10.2-bin.tar.gz.asc">Signature</a>\n'
    '<a href="apache-zookeeper-3.10.2-bin.tar.gz.sha512">Checksum</a>\n'
    '<a href="apache-zookeeper-3.10.2.tar.gz">Source</a>\n'
)

# Only external commands are faked; the updater edits real fixture files.
FAKE_TOOL = """#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
if tool == "go":
    if os.environ.get("GOTOOLCHAIN") != "auto":
        sys.exit("automatic Go toolchain selection is required")
    with open("go-commands.log", "a") as log:
        log.write(" ".join(args) + "\\n")
    if args == ["build", "-mod=readonly", "./..."]:
        if os.environ.get("FAIL_GO_BUILD"):
            sys.exit("simulated Go build failure")
        sys.exit(0)
    sys.exit("application module updates belong to Dependabot")
if tool == "make":
    if args != ["generate"]:
        sys.exit("unexpected Make invocation")
    with open("go-commands.log", "a") as log:
        log.write("make " + " ".join(args) + "\\n")
    if os.environ.get("FAIL_GENERATE"):
        sys.exit("simulated generation failure")
    sys.exit(0)
if os.environ.get("FAIL_TOOL") == tool:
    sys.exit("simulated lookup failure")
if tool == "curl":
    if args[-1] == "https://go.dev/VERSION?m=text":
        print(os.environ.get("GO_RELEASE", "go1.99.2\\ntime 2099-01-01T00:00:00Z"))
    elif args[-1] == "https://raw.githubusercontent.com/kubernetes/website/main/data/releases/schedule.yaml":
        print(os.environ["KUBERNETES_RELEASES"])
    elif args[-1] == "https://dlcdn.apache.org/zookeeper/stable/":
        print(os.environ["ZOOKEEPER_STABLE_INDEX"])
    else:
        sys.exit("unexpected release lookup")
elif tool == "gh":
    if args[-1] == "repos/kubernetes-sigs/kind/releases?per_page=100":
        versions = ("1.34.9", "1.36.9") if os.environ.get("NO_NODE_IMAGE") else (
            "1.34.9", "1.35.9", "1.35.10", "1.36.9",
        )
        body = "\\n".join(f"kindest/node:v{version}@sha256:" + "b" * 64 for version in versions)
        print(json.dumps([[{"tag_name": "v0.99.0", "body": body}]]))
        sys.exit(0)
    if args[-1] == "repos/kubernetes-sigs/controller-tools/releases?per_page=100":
        releases = []
        for version in ("1.34.9", "1.35.2", "1.35.10", "1.36.9"):
            platforms = ("linux-amd64", "darwin-arm64")
            if version == "1.35.10" or (version == "1.35.2" and os.environ.get("NO_ENVTEST_ASSETS")):
                platforms = ("linux-amd64",)
            releases.append({"tag_name": f"envtest-v{version}", "assets": [
                {"name": f"envtest-v{version}-{platform}.tar.gz"} for platform in platforms
            ]})
        print(json.dumps([releases]))
        sys.exit(0)
    repo = args[-1].removeprefix("repos/").removesuffix("/releases/latest")
    versions = {
        "helm/helm": "v4.99.0",
    }
    print(json.dumps({"tag_name": os.environ.get("RELEASE_TAG", versions[repo]),
                      "draft": False, "prerelease": False}))
elif tool == "docker":
    if args[:3] != ["buildx", "imagetools", "inspect"]:
        sys.exit("unexpected Docker invocation")
    if args[-1] != "kindest/node:v1.35.10":
        sys.exit("wrong image tag")
    print(os.environ.get("IMAGE_DIGEST", "sha256:" + "b" * 64))
else:
    sys.exit("unexpected command")
"""


class UpdateDepsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name, text in FIXTURES.items():
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        shutil.copy2(ROOT / "update-deps.py", self.root / "update-deps.py")
        (self.root / "scripts").mkdir()
        shutil.copy2(ROOT / "scripts/zookeeper-version.sh", self.root / "scripts")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("go", "gh", "docker", "make", "curl"):
            tool = self.bin / name
            tool.write_text(FAKE_TOOL)
            tool.chmod(0o755)

    def run_updater(self, cwd=None, **env):
        return subprocess.run(
            [sys.executable, str(self.root / "update-deps.py")],
            cwd=cwd or self.root,
            env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}",
                 "KUBERNETES_RELEASES": KUBERNETES_RELEASES,
                 "ZOOKEEPER_STABLE_INDEX": ZOOKEEPER_STABLE_INDEX, **env},
            text=True,
            capture_output=True,
        )

    def snapshot(self):
        return {name: (self.root / name).read_text() for name in FIXTURES}

    def test_updates_only_remaining_pins(self):
        result = self.run_updater(GOTOOLCHAIN="local")
        self.assertEqual(result.returncode, 0, result.stderr)
        after = self.snapshot()
        self.assertIn("go 1.99.2\n", after["go.mod"])
        self.assertIn("go 1.99.2\n", after["tools/go.mod"])
        self.assertIn("go 1.99.2\n", after["extra/submod/go.mod"])
        self.assertIn("go 1.25.0\n", after[".worktrees/ignored/go.mod"])
        self.assertIn("go 1.25.0\n", after["vendor/ignored/go.mod"])
        self.assertIn("ARG GO_VERSION=1.99\n", after["Dockerfile"])
        for name in (
            ".github/workflows/ci.yaml",
            ".github/workflows/release.yml",
            ".github/actions/helm-check/action.yml",
        ):
            self.assertIn("version: v4.99.0", after[name])
        self.assertIn("ENVTEST_K8S_VERSION = 1.35.2", after["Makefile"])
        workflow = after[".github/workflows/e2e.yaml"]
        self.assertIn('kubernetes: "1.35"', workflow)
        self.assertIn("kindest/node:v1.35.10@sha256:" + "b" * 64, workflow)
        self.assertNotIn("1.34", workflow)
        self.assertIn(
            "kindest/node:v1.35.10@sha256:" + "b" * 64,
            after[".github/workflows/kind-smoke.yaml"],
        )
        result = self.run_updater()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(after, self.snapshot())

    def test_runs_from_outside_the_repository(self):
        result = self.run_updater(cwd=self.bin)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("go 1.99.2\n", (self.root / "go.mod").read_text())
        self.assertTrue((self.root / "go-commands.log").exists())
        self.assertFalse((self.bin / "go-commands.log").exists())

    def test_zookeeper_follows_apaches_stable_binary_across_minor_versions(self):
        result = self.run_updater(ZOOKEEPER_STABLE_INDEX=ZOOKEEPER_STABLE_INDEX + ZOOKEEPER_BINARY_LINK)
        self.assertEqual(result.returncode, 0, result.stderr)
        name = "docker/zu/build.gradle.kts"
        self.assertEqual(self.snapshot()[name], FIXTURES[name].replace('"3.9.7"', '"3.10.2"'))

    def test_missing_ambiguous_or_prerelease_zookeeper_binary_leaves_pins_alone(self):
        before = self.snapshot()
        for index in (
            ZOOKEEPER_STABLE_INDEX.removeprefix(ZOOKEEPER_BINARY_LINK),
            ZOOKEEPER_STABLE_INDEX.replace("3.10.2", "3.10.2-rc1"),
            ZOOKEEPER_STABLE_INDEX + ZOOKEEPER_BINARY_LINK.replace("3.10.2", "3.10.3"),
        ):
            with self.subTest(index=index):
                result = self.run_updater(ZOOKEEPER_STABLE_INDEX=index)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Apache ZooKeeper stable binary archive", result.stderr)
                self.assertEqual(before, self.snapshot())

    def test_zookeeper_stable_update_does_not_downgrade(self):
        before = self.snapshot()
        result = self.run_updater(ZOOKEEPER_STABLE_INDEX=ZOOKEEPER_STABLE_INDEX.replace("3.10.2", "3.9.6"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Refusing to downgrade ZooKeeper", result.stderr)
        self.assertEqual(before, self.snapshot())

    def test_failed_or_invalid_metadata_does_not_edit_build_pins(self):
        before = self.snapshot()
        for env in (
            {"FAIL_TOOL": "curl"},
            {"FAIL_TOOL": "gh"},
            {"FAIL_TOOL": "docker"},
            {"RELEASE_TAG": ""},
            {"RELEASE_TAG": "v3.0.0-rc.1"},
            {"IMAGE_DIGEST": "not-a-digest"},
            {"GO_RELEASE": ""},
            {"GO_RELEASE": "go1.99rc1"},
            {"GO_RELEASE": "go1.99"},
            {"KUBERNETES_RELEASES": "other: []"},
            {"KUBERNETES_RELEASES": KUBERNETES_RELEASES.replace("endOfLifeDate:", "invalid:")},
            {"KUBERNETES_RELEASES": KUBERNETES_RELEASES.split('- release: "1.36"')[0]},
            {"NO_NODE_IMAGE": "1"},
            {"NO_ENVTEST_ASSETS": "1"},
        ):
            with self.subTest(env=env):
                for name, text in before.items():
                    (self.root / name).write_text(text)
                result = self.run_updater(**env)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(before, self.snapshot())

    def test_kubernetes_test_pins_are_not_downgraded(self):
        for name, old, error in (
            (".github/workflows/e2e.yaml", "1.34.1", "Refusing to downgrade kind node"),
            ("Makefile", "1.34.1", "No published envtest assets"),
        ):
            with self.subTest(name=name):
                path = self.root / name
                path.write_text(FIXTURES[name].replace(old, "1.36.1"))
                before = self.snapshot()
                result = self.run_updater()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertEqual(before, self.snapshot())
                path.write_text(FIXTURES[name])

    def test_go_version_is_not_downgraded(self):
        original = self.snapshot()
        for modfile in ("go.mod", "tools/go.mod"):
            with self.subTest(modfile=modfile):
                for filename, text in original.items():
                    (self.root / filename).write_text(text)
                (self.root / modfile).write_text("module example.org/test\n\ngo 1.100.0\n")
                before = self.snapshot()
                result = self.run_updater()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Refusing to downgrade Go in {modfile}", result.stderr)
                self.assertEqual(before, self.snapshot())

    def test_missing_pins_fail_without_partial_updates(self):
        original = self.snapshot()
        for name, old, new in (
            ("Dockerfile", "ARG GO_VERSION=", "ARG OTHER="),
            ("go.mod", "\ngo ", "\nnot-go "),
            ("tools/go.mod", "\ngo ", "\nnot-go "),
            ("Makefile", "ENVTEST_K8S_VERSION", "OTHER_VERSION"),
            (".github/workflows/e2e.yaml", "kindest/node:", "bad/node:"),
            (".github/workflows/release.yml", "version: v4.0.0", "version: latest"),
        ):
            with self.subTest(name=name):
                for filename, text in original.items():
                    (self.root / filename).write_text(text)
                (self.root / name).write_text(original[name].replace(old, new))
                before = self.snapshot()
                result = self.run_updater()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(name, result.stderr)
                self.assertEqual(before, self.snapshot())

    def test_dependabot_managed_dependencies_are_unchanged(self):
        before = self.snapshot()
        result = self.run_updater()
        self.assertEqual(result.returncode, 0, result.stderr)
        after = self.snapshot()
        self.assertEqual(after["go.mod"], before["go.mod"].replace("go 1.25.0", "go 1.99.2"))
        self.assertEqual(after["tools/go.mod"],
                         before["tools/go.mod"].replace("go 1.25.0", "go 1.99.2"))
        self.assertEqual(after["go.sum"], before["go.sum"])
        for filename in before:
            if filename.startswith("tools/") and filename != "tools/go.mod":
                self.assertEqual(after[filename], before[filename])
        self.assertEqual(after["Dockerfile"],
                         before["Dockerfile"].replace("GO_VERSION=1.25", "GO_VERSION=1.99"))
        for filename in (".github/workflows/ci.yaml", ".github/workflows/release.yml"):
            actions_before = [line for line in before[filename].splitlines() if "uses:" in line]
            actions_after = [line for line in after[filename].splitlines() if "uses:" in line]
            self.assertEqual(actions_before, actions_after)
        commands = (self.root / "go-commands.log").read_text().splitlines()
        self.assertFalse(any(command.startswith(("get ", "mod ")) for command in commands))
        self.assertIn("build -mod=readonly ./...", commands)

    def test_build_or_generation_failure_is_not_reported_as_success(self):
        for variable, message in (
            ("FAIL_GO_BUILD", "simulated Go build failure"),
            ("FAIL_GENERATE", "simulated generation failure"),
        ):
            with self.subTest(variable=variable):
                result = self.run_updater(**{variable: "1"})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertNotIn("update completed!", result.stdout)
                if variable == "FAIL_GO_BUILD":
                    self.assertNotIn(
                        "make generate",
                        (self.root / "go-commands.log").read_text(),
                    )


if __name__ == "__main__":
    unittest.main()
