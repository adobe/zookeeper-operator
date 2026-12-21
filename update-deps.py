#!/usr/bin/env python3
"""Update pins not managed by Dependabot; validate and regenerate.

Dependabot owns Go modules, GitHub Actions references, Docker base images, and
Gradle dependencies other than ZooKeeper. This script never upgrades Go modules.
"""

from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
ENVTEST_PLATFORMS = ("linux-amd64", "darwin-arm64")


def run(*command):
    subprocess.run(command, check=True)


def output(*command):
    return subprocess.check_output(command, text=True).strip()


def stable_version(version):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError(f"Expected a stable release version, got {version!r}")
    return version


def version_tuple(version):
    return tuple(map(int, version.removeprefix("v").split(".")))


def latest_release(repo):
    release = json.loads(output("gh", "api", "--hostname", "github.com",
                                f"repos/{repo}/releases/latest"))
    if release.get("draft") or release.get("prerelease"):
        raise ValueError(f"Expected a stable release for {repo}")
    return stable_version(release.get("tag_name", ""))


def releases(repo):
    pages = json.loads(output("gh", "api", "--paginate", "--slurp",
                              f"repos/{repo}/releases?per_page=100"))
    return [release for page in pages for release in page
            if not release.get("draft") and not release.get("prerelease")]


def image_digest(image):
    digest = output("docker", "buildx", "imagetools", "inspect", "--format",
                    "{{.Manifest.Digest}}", image)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError(f"Invalid image digest for {image}: {digest!r}")
    return digest


def repo_files(pattern):
    return sorted(
        path.as_posix()
        for path in Path(".").rglob(pattern)
        if path.is_file()
        and not any(part.startswith(".") or part == "vendor" for part in path.parts[:-1])
    )


def github_yaml_files():
    paths = []
    for directory in (".github/workflows", ".github/actions"):
        base = Path(directory)
        if base.is_dir():
            paths.extend(
                path.as_posix()
                for path in base.rglob("*")
                if path.is_file() and path.suffix in (".yml", ".yaml")
            )
    return sorted(paths)


class BuildPins:
    """Stage edits until all metadata and pin matches have been validated."""

    def __init__(self):
        self.files = {}

    def update(self, filename, pattern, value, expected=1):
        text = self.files.get(filename)
        if text is None:
            text = Path(filename).read_text()
        text, count = re.subn(pattern, lambda match: match[1] + value,
                              text, flags=re.MULTILINE)
        if count != expected:
            raise ValueError(
                f"Expected {expected} build pin(s) in {filename} for {pattern!r}, found {count}"
            )
        self.files[filename] = text

    def write(self):
        for filename, text in self.files.items():
            Path(filename).write_text(text)


def update_go(pins):
    release = output("curl", "--fail", "--silent", "--show-error",
                     "https://go.dev/VERSION?m=text").partition("\n")[0]
    match = re.fullmatch(r"go([0-9]+\.[0-9]+\.[0-9]+)", release)
    if not match:
        raise ValueError(f"Expected a stable Go release, got {release!r}")
    version = match[1]

    modfiles = repo_files("go.mod")
    if "go.mod" not in modfiles:
        raise ValueError("Expected root go.mod")
    for modfile in modfiles:
        current = re.findall(r"^go ([0-9]+\.[0-9]+(?:\.[0-9]+)?)$",
                             Path(modfile).read_text(), re.MULTILINE)
        if len(current) != 1:
            raise ValueError(f"Expected one Go version directive in {modfile}")
        if version_tuple(version) < version_tuple(current[0]):
            raise ValueError(
                f"Refusing to downgrade Go in {modfile} from {current[0]} to {version}"
            )
        pins.update(modfile, r"^(go )[0-9.]+$", version)

    major_minor = ".".join(version.split(".")[:2])
    dockerfiles = [
        filename for filename in repo_files("Dockerfile*")
        if re.search(r"^ARG GO_VERSION=", Path(filename).read_text(), re.MULTILINE)
    ]
    if not dockerfiles:
        raise ValueError("Expected at least one Dockerfile with ARG GO_VERSION")
    for filename in dockerfiles:
        pins.update(filename, r"^(ARG GO_VERSION=)[0-9.]+$", major_minor)
    print(f"Go: {version}", flush=True)


def oldest_supported_kubernetes():
    schedule = output("curl", "--fail", "--silent", "--show-error", "--max-time", "30",
                      "https://raw.githubusercontent.com/kubernetes/website/main/data/releases/schedule.yaml")
    entries = json.loads(subprocess.check_output(
        ["yq", "-o=json", ".schedules", "-"], input=schedule, text=True))
    if not isinstance(entries, list):
        raise ValueError("Missing upstream Kubernetes release schedule")

    today = datetime.now(timezone.utc).date()
    supported = []
    for entry in entries:
        minor = entry.get("release") if isinstance(entry, dict) else None
        if not isinstance(minor, str) or not re.fullmatch(r"[0-9]+\.[0-9]+", minor):
            raise ValueError("Invalid upstream Kubernetes release schedule entry")
        released = date.fromisoformat(str(entry.get("releaseDate")))
        eol = date.fromisoformat(str(entry.get("endOfLifeDate")))
        if released >= eol:
            raise ValueError(f"Invalid Kubernetes {minor} release and end-of-life dates")
        if released <= today < eol:
            supported.append(minor)
    if not supported:
        raise ValueError("No supported upstream Kubernetes release found")
    return min(supported, key=version_tuple)


def update_kind(pins, minor):
    images = []
    for release in releases("kubernetes-sigs/kind"):
        images.extend(re.findall(
            rf"kindest/node:v({re.escape(minor)}\.[0-9]+)@(sha256:[0-9a-f]{{64}})",
            release.get("body") or ""))
    if not images:
        raise ValueError(f"No published kind node image for Kubernetes {minor}")
    version, digest = max(images, key=lambda item: version_tuple(item[0]))
    if image_digest(f"kindest/node:v{version}") != digest:
        raise ValueError(f"kind node digest does not match the published release: v{version}")

    pattern = r"(kindest/node:v)([0-9]+\.[0-9]+\.[0-9]+)@sha256:[0-9a-f]{64}"
    matched = 0
    for filename in github_yaml_files():
        current = [pin for _, pin in re.findall(pattern, Path(filename).read_text())]
        if not current:
            continue
        newest = max(current, key=version_tuple)
        if version_tuple(version) < version_tuple(newest):
            raise ValueError(f"Refusing to downgrade kind node in {filename} from {newest} to {version}")
        pins.update(filename, pattern, f"{version}@{digest}", expected=len(current))
        matched += len(current)
    if not matched:
        raise ValueError("Expected at least one kindest/node image pin in .github")
    pins.update(
        ".github/workflows/e2e.yaml",
        r'^([ \t]*- kubernetes: ")[0-9]+\.[0-9]+(?="$\n'
        rf'[ \t]+node_image: kindest/node:v{re.escape(version)}@{digest}$)',
        minor,
    )
    print(f"kind Kubernetes {minor}: v{version}@{digest}", flush=True)


def update_envtest(pins, minor):
    current = re.findall(r"^ENVTEST_K8S_VERSION = ([0-9]+\.[0-9]+\.[0-9]+)$",
                         Path("Makefile").read_text(), re.MULTILINE)
    if len(current) != 1:
        raise ValueError("Expected one ENVTEST_K8S_VERSION pin in Makefile")
    current = current[0]
    candidates = []
    for release in releases("kubernetes-sigs/controller-tools"):
        match = re.fullmatch(r"envtest-v([0-9]+\.[0-9]+\.[0-9]+)", release.get("tag_name", ""))
        if not match:
            continue
        version = match[1]
        required = {f"envtest-v{version}-{platform}.tar.gz" for platform in ENVTEST_PLATFORMS}
        assets = {asset["name"] for asset in release.get("assets", [])}
        if (version.startswith(minor + ".")
                and version_tuple(version) >= version_tuple(current)
                and required <= assets):
            candidates.append(version)
    if not candidates:
        raise ValueError(f"No published envtest assets for Kubernetes {minor} at least {current}")
    version = max(candidates, key=version_tuple)
    pins.update("Makefile", r"^(ENVTEST_K8S_VERSION = )[0-9.]+$", version)
    print(f"envtest Kubernetes: {version}", flush=True)


def update_helm(pins):
    version = latest_release("helm/helm")
    matched = 0
    for filename in github_yaml_files():
        uses = len(re.findall(r"uses: azure/setup-helm@\S+", Path(filename).read_text()))
        if not uses:
            continue
        pins.update(
            filename,
            r"(uses: azure/setup-helm@\S+\n[ \t]+with:\n[ \t]+version: )v[0-9.]+$",
            version,
            expected=uses,
        )
        matched += uses
    if not matched:
        raise ValueError("Expected at least one azure/setup-helm pin in .github")
    print(f"Helm: {version}", flush=True)


def update_zookeeper(pins):
    index = output("curl", "--fail", "--silent", "--show-error", "--max-time", "30",
                   "https://dlcdn.apache.org/zookeeper/stable/")
    versions = set(re.findall(
        r"""<a\b[^>]*\shref\s*=\s*['"]apache-zookeeper-([0-9]+\.[0-9]+\.[0-9]+)-bin\.tar\.gz['"]""",
        index))
    if len(versions) != 1:
        raise ValueError("Expected one Apache ZooKeeper stable binary archive in the distribution directory")
    version, = versions
    current = output("./scripts/zookeeper-version.sh")
    if version_tuple(version) < version_tuple(current):
        raise ValueError(f"Refusing to downgrade ZooKeeper from {current} to {version}")
    pins.update("docker/zu/build.gradle.kts", r'^(val zookeeperVersion = ")[0-9.]+(?="$)', version)
    print(f"ZooKeeper stable: {version}", flush=True)


def main():
    os.chdir(ROOT)
    for command in ("go", "gh", "docker", "make", "curl", "yq"):
        if shutil.which(command) is None:
            raise ValueError(f"Required command not found: {command}")
    os.environ["GOTOOLCHAIN"] = "auto"

    pins = BuildPins()
    update_go(pins)
    minor = oldest_supported_kubernetes()
    update_kind(pins, minor)
    update_envtest(pins, minor)
    update_helm(pins)
    update_zookeeper(pins)
    pins.write()

    # Validate the existing module graph without modifying Dependabot's files.
    run("go", "build", "-mod=readonly", "./...")
    run("make", "generate")
    print("Go toolchain and build pins update completed!", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Dependency update failed: {error}")
