#!/usr/bin/env python3
"""Prove a pinned U-Boot commit resolves from a local BB_GIT_SHALLOW tarball offline.

The shared download mirror is never written: the tarball is extracted into a
private temporary directory, all remotes are removed there, and the pinned
commit is resolved with the file-only Git protocol, an empty HOME and no
system/global Git configuration. This proves object reuse from the tarball, not
a device boot or a network fetch.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

UBOOT_REV = "3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_extract(archive: tarfile.TarFile, destination: Path) -> None:
    """Extract only regular files/directories contained in destination."""
    root = destination.resolve()
    for member in archive.getmembers():
        target = (destination / member.name).resolve()
        if not target.is_relative_to(root):
            raise ValueError("tarball entry escapes extraction directory: " + member.name)
        if member.issym() or member.islnk():
            raise ValueError("tarball contains links: " + member.name)
        if not (member.isfile() or member.isdir()):
            raise ValueError("tarball contains a non-regular entry: " + member.name)
    try:
        archive.extractall(destination, filter="data")
    except TypeError:  # Python < 3.12 has no extraction filter
        archive.extractall(destination)


def run(command: list[str], cwd: Path, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True,
                            text=True, check=False)
    if result.returncode:
        raise RuntimeError("command failed: " + " ".join(command) + "\n" + result.stderr.strip())
    return result.stdout


def proof(tarball: Path, expected_sha256: str | None = None,
          revision: str = UBOOT_REV) -> dict:
    tarball = tarball.resolve()
    digest = sha256_file(tarball)
    if expected_sha256 and digest != expected_sha256:
        raise ValueError(f"tarball sha256 {digest} != expected {expected_sha256}")
    with tempfile.TemporaryDirectory(prefix="uboot-shallow-reuse.") as temporary:
        work = Path(temporary)
        source = work / "src"
        source.mkdir()
        home = work / "home"
        home.mkdir()
        with tarfile.open(tarball, "r:gz") as archive:
            safe_extract(archive, source)
        if not (source / ".git").exists():
            raise ValueError("tarball has no .git directory")
        remotes = run(["git", "remote"], source).split()
        for remote in remotes:
            run(["git", "remote", "remove", remote], source)
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
            "GIT_ALLOW_PROTOCOL": "file",
            "GIT_TERMINAL_PROMPT": "0",
            "http_proxy": "http://127.0.0.1:1",
            "https_proxy": "http://127.0.0.1:1",
            "no_proxy": "",
        }
        run(["git", "checkout", "-B", "reuse-check", revision], source, env)
        resolved = run(["git", "rev-parse", "HEAD"], source, env).strip()
        object_type = run(["git", "cat-file", "-t", revision], source, env).strip()
        subject = run(["git", "log", "-1", "--format=%s", revision], source, env).strip()
        shallow = source / ".git" / "shallow"
        return {
            "tarball_path": str(tarball),
            "tarball_bytes": tarball.stat().st_size,
            "tarball_sha256": digest,
            "expected_revision": revision,
            "resolved_revision": resolved,
            "object_type": object_type,
            "subject": subject,
            "remotes_removed": remotes,
            "shallow_marker_contains_pin": (
                shallow.is_file() and revision in shallow.read_text().split()
            ),
            "network_allowed": False,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tarball", type=Path, required=True)
    parser.add_argument("--sha256", default=None)
    parser.add_argument("--revision", default=UBOOT_REV)
    args = parser.parse_args()
    for key, value in proof(args.tarball, args.sha256, args.revision).items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
