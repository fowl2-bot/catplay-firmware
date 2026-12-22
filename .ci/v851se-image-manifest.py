#!/usr/bin/env python3
"""Validate experimental V851SE Yocto outputs; publish provenance even on failure.

This is a build-only gate, not a claim of bootability, flashability or recovery.
Never read external stock/vendor dumps or add them to build artifacts.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

MACHINE = "v851se-yunlian"
REGULATORY_COUNTRY_DEFINITION = (
    "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/hostapd/hostapd_templates.rs"
)
REGULATORY_COUNTRY_RE = re.compile(
    r'pub const DEFAULT_REGULATORY_COUNTRY: &str = "([A-Z]{2})";'
)
NEEDED_PACKAGES = frozenset({
    "catplay", "catplay-g-iphone", "aic8800", "aic8800-fw-aic8800d80",
    "hostapd", "bluez5",
})
FORBIDDEN_NAMES = re.compile(r"(?:stock|nand.*dump|mtd.*dump|private.*backup)", re.I)
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
NOTICE = "NOT FLASHABLE / NO VERIFIED RECOVERY"


def build_log_diagnostics(raw: str) -> tuple[list[str], list[str]]:
    """Extract actual BitBake WARNING/ERROR lines even when colored."""
    lines = ANSI_RE.sub("", raw).splitlines()
    warnings, errors = [], []
    for line in lines:
        candidate = line.strip()
        if candidate.startswith("WARNING:"):
            warnings.append(candidate[:500])
        elif candidate.startswith("ERROR:"):
            errors.append(candidate[:500])
    return warnings, errors


def git_rev(directory: Path) -> str | None:
    result = subprocess.run(["git", "-C", str(directory), "rev-parse", "HEAD"],
                            capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def git_submodules(directory: Path) -> dict[str, str]:
    result = subprocess.run(["git", "-C", str(directory), "submodule", "status"],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        return {}
    entries = {}
    for line in result.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2:
            entries[parts[1]] = parts[0].lstrip("+-U")
    return entries


def regulatory_country(source: Path) -> dict:
    """Read the configured V851SE regulatory country and its definition site."""
    definition = source / REGULATORY_COUNTRY_DEFINITION
    if not definition.is_file():
        return {"country": None, "source": None}
    match = REGULATORY_COUNTRY_RE.search(definition.read_text(errors="replace"))
    if not match:
        return {"country": None, "source": None}
    return {"country": match.group(1), "source": REGULATORY_COUNTRY_DEFINITION + ":DEFAULT_REGULATORY_COUNTRY"}


def inspect(root: Path, build_ok: bool) -> tuple[list[dict], list[str], dict]:
    artifacts = []
    problems = []
    image_dir = root / "tmp/deploy/images" / MACHINE
    if not image_dir.is_dir():
        candidates = list(root.glob("tmp*/deploy/images/" + MACHINE))
        if candidates:
            image_dir = candidates[0]
    files = sorted(p for p in root.rglob("*") if p.is_file())
    for path in files:
        relative = path.relative_to(root).as_posix()
        if FORBIDDEN_NAMES.search(path.name):
            problems.append("Forbidden private/stock-looking artifact: " + relative)
            continue
        if not path.resolve().is_relative_to(root.resolve()):
            problems.append("Artifact symlink escapes output directory: " + relative)
            continue
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        artifacts.append({"path": relative, "bytes": path.stat().st_size, "sha256": digest.hexdigest()})

    board_files = [p for p in files if p.is_relative_to(image_dir)]
    names = [p.name for p in board_files]
    package_files = [p for p in board_files if
                     p.name.startswith("c2a-initrd-image-" + MACHINE) and
                     p.name.endswith(".manifest")]
    packages = set()
    if package_files:
        for line in package_files[0].read_text().splitlines():
            parts = line.split()
            if parts:
                packages.add(parts[0])
    if build_ok:
        if not any(n == MACHINE + ".dtb" or n.startswith(MACHINE + "-") and n.endswith(".dtb")
                   for n in names):
            problems.append("Missing board DTB: " + MACHINE + ".dtb")
        if not any(n == "fitImage" or n.startswith("fitImage-") for n in names):
            problems.append("Missing FIT kernel image for V851SE")
        if not any(n.startswith("c2a-initrd-image-" + MACHINE) and ".erofs" in n
                   for n in names):
            problems.append("Missing CatPlay immutable EROFS image for V851SE")
        if not any(n.startswith("c2a-system-image-" + MACHINE) and ".ubi" in n
                   for n in names):
            problems.append("Missing persistent UBI image for V851SE")
        # Check file format signatures, not merely a successful task name.
        signatures = (
            ("board DTB", lambda n: n == MACHINE + ".dtb", 0, bytes.fromhex("d00dfeed")),
            ("FIT kernel", lambda n: n == "fitImage" or n.startswith("fitImage-"), 0, bytes.fromhex("d00dfeed")),
            ("EROFS image", lambda n: n.startswith("c2a-initrd-image-" + MACHINE) and ".erofs" in n, 1024, bytes.fromhex("e2e1f5e0")),
            ("UBI persist", lambda n: n.startswith("c2a-system-image-" + MACHINE) and n.endswith(".ubi"), 0, b"UBI#"),
        )
        for label, selector, offset, magic in signatures:
            matching = [p for p in board_files if selector(p.name)]
            if matching:
                with matching[0].open("rb") as candidate:
                    candidate.seek(offset)
                    if candidate.read(len(magic)) != magic:
                        problems.append("Invalid " + label + " signature: " + matching[0].name)
        if not any("u-boot" in n and n.endswith(".bin") for n in names):
            problems.append("Missing experimental U-Boot build output")
        if not package_files:
            problems.append("Missing deployed image package manifest")
        else:
            problems.extend("Missing installed package: " + name
                            for name in sorted(NEEDED_PACKAGES - packages))
            if not any(name.startswith("kernel-module-") for name in packages):
                problems.append("No installed kernel-module-* package found")
    return artifacts, problems, {
        "image_directory": image_dir.relative_to(root).as_posix() if image_dir.is_relative_to(root) else None,
        "installed_packages": sorted(packages),
    }


def generate(args: argparse.Namespace) -> int:
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    root = args.artifacts.resolve()
    log = args.log.read_text(errors="replace") if args.log.is_file() else ""
    warnings, errors = build_log_diagnostics(log)
    successful = args.build_exit == 0
    artifacts, problems, image = inspect(root, successful) if root.exists() else ([], [], {})
    if not root.exists():
        problems.append("Missing build artifacts output directory")
    if not successful:
        if args.phase == "preflight":
            problems.append("CI prerequisite failed before BitBake started; inspect failed workflow step")
        else:
            problems.append("BitBake build exited " + str(args.build_exit))
    source = args.source.resolve()
    country = regulatory_country(source)
    if successful and country["country"] is None:
        problems.append("Missing configured regulatory country in " + REGULATORY_COUNTRY_DEFINITION)
    provenance = {
        "firmware_git_revision": git_rev(source),
        "engine_git_revision": git_rev(args.engine),
        "yocto_layers": git_submodules(source),
        "machine": MACHINE,
        "targets": ["c2a-system-bundle", "virtual/bootloader", "virtual/dtb"],
        "distribution": "c2a-musl",
        "image_recipes": ["c2a-initrd-image", "c2a-system-image", "c2a-system-bundle"],
        "regulatory_country": country["country"],
        "regulatory_country_source": country["source"],
        "cache_mode": args.cache_mode,
        "github_run": args.run_url,
        "elapsed_seconds": args.elapsed_seconds,
    }
    result = {
        "notice": NOTICE,
        "status": "BUILD VALIDATED (NOT HARDWARE TESTED)" if successful and not problems else "FAILED / INCOMPLETE",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "provenance": provenance,
        "build_exit_code": args.build_exit,
        "build_phase": args.phase,
        "warnings_in_build_log": len(warnings),
        "errors_in_build_log": len(errors),
        "build_errors": errors[:30],
        "build_warnings": warnings[:30],
        "problems": problems,
        "image": image,
        "artifacts": artifacts,
        "limitations": [
            "No device access, board boot test, or USB/BT/Wi-Fi functional test",
            "Raw SPI-NAND identification, ECC, layout and recovery unverified",
            "Artifact hashes do not imply bit-for-bit reproducibility across independent clean builds",
            "Build artifacts are experimental CI evidence, not installation or release files",
            "EROFS/UBI/full-image binaries with opaque AIC8800 radio firmware are withheld from public artifacts pending redistribution review",
        ],
    }
    (output / "manifest.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    lines = [f"# V851SE experimental CI — {result['status']}", "",
             f"**{NOTICE}**", "",
             f"- Firmware: `{provenance['firmware_git_revision']}`",
             f"- CatPlay engine: `{provenance['engine_git_revision']}`",
             f"- MACHINE: `{MACHINE}`; distro: `c2a-musl`",
             f"- Targets: {', '.join(provenance['targets'])}",
             f"- Cache: {args.cache_mode}; phase: {args.phase}; exit: {args.build_exit}; elapsed: {args.elapsed_seconds}s",
             f"- Build-log warnings: {result['warnings_in_build_log']}; errors: {result['errors_in_build_log']}",
             f"- Files hashed: {len(artifacts)}", "",
             "## Problems", ""]
    lines.extend(["- " + problem for problem in problems] or ["- None in compile/artifact checks"])
    lines += ["", "## BitBake diagnostics", ""]
    lines.extend(["- " + error for error in errors[:30]] or ["- No BitBake ERROR lines detected"])
    lines += ["", "## Safety", "",
              "No device execution, bootability, wireless AP operation, NAND geometry or recovery validated.",
              "A successful build is not permission to flash.", ""]
    (output / "README.md").write_text("\n".join(lines))
    (output / "SHA256SUMS").write_text("".join(
        item["sha256"] + "  " + item["path"] + "\n" for item in artifacts
    ))
    print("\n".join(lines), flush=True)
    return 0 if successful and not problems else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--build-exit", type=int, required=True)
    parser.add_argument("--cache-mode", choices=("warm", "cold"), required=True)
    parser.add_argument("--phase", choices=("preflight", "bitbake"), default="bitbake")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--elapsed-seconds", type=int, default=0)
    return generate(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
