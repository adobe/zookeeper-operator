#!/usr/bin/env python3
"""Update toolchain/build pins not managed by Dependabot; validate and regenerate.

Dependabot owns Go modules, GitHub Actions references, Docker base images, and
Gradle dependencies. This script never resolves or upgrades application modules.
"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parent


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


class BuildPins:
    """Stage edits until all metadata and pin matches have been validated."""

    def __init__(self):
        self.files = {}

    def update(self, filename, pattern, value):
        text = self.files.get(filename)
        if text is None:
            text = Path(filename).read_text()
        text, count = re.subn(pattern, lambda match: match[1] + value,
                              text, flags=re.MULTILINE)
        if count != 1:
            raise ValueError(
                f"Expected one build pin in {filename} for {pattern!r}, found {count}"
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
    current = re.findall(r"^go ([0-9]+\.[0-9]+(?:\.[0-9]+)?)$",
                         Path("go.mod").read_text(), re.MULTILINE)
    if len(current) != 1:
        raise ValueError("Expected one Go version directive in go.mod")
    if version_tuple(version) < version_tuple(current[0]):
        raise ValueError(f"Refusing to downgrade Go from {current[0]} to {version}")
    pins.update("go.mod", r"^(go )[0-9.]+$", version)
    pins.update("Dockerfile", r"^(ARG GO_VERSION=)[0-9.]+$",
                ".".join(version.split(".")[:2]))
    print(f"Go: {version}", flush=True)


def update_kind(pins):
    images = []
    for release in releases("kubernetes-sigs/kind"):
        images.extend(re.findall(
            r"kindest/node:v([0-9]+\.[0-9]+\.[0-9]+)@(sha256:[0-9a-f]{64})",
            release.get("body") or ""))
    workflow = ".github/workflows/e2e.yaml"
    current_versions = re.findall(
        r"node_image: kindest/node:v([0-9]+\.[0-9]+\.[0-9]+)@sha256:[0-9a-f]{64}",
        Path(workflow).read_text())
    if not current_versions:
        raise ValueError("Expected pinned kind matrix node images")
    for current in current_versions:
        minor = ".".join(current.split(".")[:2])
        candidates = [(version, digest) for version, digest in images
                      if version.startswith(minor + ".")
                      and version_tuple(version) >= version_tuple(current)]
        if not candidates:
            raise ValueError(
                f"No published kind node image for Kubernetes {minor} at least {current}"
            )
        version, digest = max(candidates, key=lambda item: version_tuple(item[0]))
        if image_digest(f"kindest/node:v{version}") != digest:
            raise ValueError(f"kind node digest does not match the published release: v{version}")
        pins.update(workflow,
                    rf"(node_image: kindest/node:v){re.escape(minor)}\.[0-9]+@sha256:[0-9a-f]{{64}}",
                    f"{version}@{digest}")
        print(f"kind Kubernetes {minor}: v{version}@{digest}", flush=True)


def update_envtest(pins):
    current = re.findall(r"^ENVTEST_K8S_VERSION = ([0-9]+\.[0-9]+\.[0-9]+)$",
                         Path("Makefile").read_text(), re.MULTILINE)
    if len(current) != 1:
        raise ValueError("Expected one ENVTEST_K8S_VERSION pin in Makefile")
    current = current[0]
    minor = ".".join(current.split(".")[:2])
    candidates = []
    for release in releases("kubernetes-sigs/controller-tools"):
        match = re.fullmatch(r"envtest-v([0-9]+\.[0-9]+\.[0-9]+)", release.get("tag_name", ""))
        if not match:
            continue
        version = match[1]
        required = {f"envtest-v{version}-{platform}.tar.gz"
                    for platform in ("linux-amd64", "darwin-arm64")}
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
    for filename in (".github/workflows/ci.yaml", ".github/workflows/release.yml"):
        pins.update(
            filename,
            r"(uses: azure/setup-helm@\S+\n[ \t]+with:\n[ \t]+version: )v[0-9.]+$",
            version,
        )
    print(f"Helm: {version}", flush=True)


def main():
    os.chdir(ROOT)
    for command in ("go", "gh", "docker", "make", "curl"):
        if shutil.which(command) is None:
            raise ValueError(f"Required command not found: {command}")
    os.environ["GOTOOLCHAIN"] = "auto"

    pins = BuildPins()
    update_go(pins)
    update_kind(pins)
    update_envtest(pins)
    update_helm(pins)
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
