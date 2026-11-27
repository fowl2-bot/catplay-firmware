#!/usr/bin/env python3
"""Fail-closed metadata validation of *real* built AIC8800 kernel modules.

Input: private, local BitBake AIC install images retained through rm_work.
Output: text/JSON metadata only. Never serialise or publish module bytes.
Checks ELF architecture, vermagic, modinfo dependencies, and generated
Module.symvers exports. Not a modprobe/symbol resolution or RF test.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Callable

EXPECTED_MODULES = frozenset(("aic8800_bsp.ko", "aic8800_fdrv.ko", "aic8800_btlpm.ko"))
MODINFO_LINE = re.compile(r"^\s*\[\s*[0-9a-fA-F]+\]\s+([A-Za-z][A-Za-z0-9_]*)=(.*)$", re.M)


class AbiError(ValueError):
    pass


def parse_modinfo(text: str, name: str) -> dict[str, str]:
    """Decode readelf .modinfo, rejecting ambiguous ABI-critical metadata.

    Multiple alias=/firmware= records are legitimate; multiple vermagic or
    depends strings are ambiguous and must never be last-write-wins.
    """
    fields = MODINFO_LINE.findall(text)
    for tag in ("vermagic", "depends"):
        if sum(key == tag for key, _ in fields) > 1:
            raise AbiError(f"{name}: duplicate {tag} entries in ELF .modinfo")
    return dict(fields)


def read_modinfo(path: Path) -> str:
    try:
        result = subprocess.run(
            ["readelf", "-p", ".modinfo", str(path)],
            text=True, capture_output=True, check=False,
        )
    except FileNotFoundError as exc:
        raise AbiError("readelf is required for real ELF module verification") from exc
    if result.returncode:
        raise AbiError(f"readelf failed on {path.name}: {result.stderr.strip()}")
    return result.stdout


def read_elf_header(path: Path) -> str:
    try:
        result = subprocess.run(["readelf", "-h", str(path)], text=True,
                                capture_output=True, check=False)
    except FileNotFoundError as exc:
        raise AbiError("readelf is required for target ELF header verification") from exc
    if result.returncode:
        raise AbiError(f"readelf header check failed on {path.name}: {result.stderr.strip()}")
    return result.stdout


def read_comment(path: Path) -> str:
    try:
        result = subprocess.run(
            ["readelf", "-p", ".comment", str(path)],
            text=True, capture_output=True, check=False,
        )
    except FileNotFoundError as exc:
        raise AbiError("readelf is required for ELF .comment verification") from exc
    if result.returncode:
        raise AbiError(f"readelf .comment check failed on {path.name}: {result.stderr.strip()}")
    return result.stdout


def verify_arm_elf(header: str, name: str) -> None:
    # The V851SE userspace is Cortex-A7 (ARM32 little-endian). A stale host
    # ELF, ARM64 module, linked executable, or big-endian module is not a
    # valid install artifact regardless of its textual .modinfo fields.
    required = (
        (r"(?m)^\s*Class:\s*ELF32\s*$", "ELF32"),
        (r"(?m)^\s*Data:\s*2's complement, little endian\s*$", "little-endian"),
        (r"(?m)^\s*Type:\s*REL\s+\(", "relocatable ELF"),
        (r"(?m)^\s*Machine:\s*ARM\s*$", "ARM32"),
    )
    for pattern, meaning in required:
        if not re.search(pattern, header):
            raise AbiError(f"{name}: expected {meaning} kernel module ELF header")


def inspect_modules(root: Path, reader: Callable[[Path], str] = read_modinfo,
                    header_reader: Callable[[Path], str] = read_elf_header,
                    kernel_release: str | None = None,
                    comment_reader: Callable[[Path], str] = read_comment,
                    expected_compiler: str | None = None) -> dict:
    """Validate the three Kbuild modules' actual .modinfo kernel ABI contracts."""
    root = root.resolve()
    if not root.is_dir():
        raise AbiError(f"module export root is absent: {root}")
    modules: dict[str, Path] = {}
    # Do NOT traverse the entire Yocto build root: downloaded sources and
    # sstate-cache may contain millions of unrelated files. Only inspect the
    # AIC install image for this machine; nothing outside it is an ABI proof.
    for image_dir in root.glob("tmp*/work/*/aic8800/*/image"):
      for path in image_dir.rglob("*.ko"):
        if path.name not in EXPECTED_MODULES:
            continue
        if path.name in modules:
            raise AbiError(f"duplicate module export: {path.name}")
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise AbiError(f"module is absent or leaves export root: {path.name}")
        modules[path.name] = path
    if set(modules) != EXPECTED_MODULES:
        candidates = sorted(root.glob("tmp*/work/*/aic8800/*/image"))
        hint = (
            "no AIC install-image workdir retained; check RM_WORK_EXCLUDE for rm_work"
            if not candidates else
            "retained AIC install-image dirs: " + ", ".join(str(p.relative_to(root)) for p in candidates[:3])
        )
        raise AbiError(
            f"missing AIC modules: {sorted(EXPECTED_MODULES - set(modules))}; "
            f"found: {sorted(modules)}; {hint}"
        )

    # A matching kernel release/vermagic is not enough if the BSP, FDRV and
    # BTLPM files were collected from different recipe revisions. Require a
    # single retained BitBake AIC recipe workdir for the complete module set,
    # and bind Module.symvers to that *same* build, never an unrelated cache.
    recipe_workdirs = set()
    for path in modules.values():
        relative = path.relative_to(root).parts
        if relative.count("image") != 1:
            raise AbiError(f"expected exactly one install image marker: {path.name}")
        idx = relative.index("image")
        recipe_workdirs.add(root.joinpath(*relative[:idx]))
    if len(recipe_workdirs) != 1:
        raise AbiError("mixed AIC BitBake workdirs: modules do not come from one coherent recipe build")
    recipe_workdir = next(iter(recipe_workdirs))

    report = []
    all_versions = set()
    for name, path in sorted(modules.items()):
        parts = path.relative_to(root).parts
        # The module MUST come from the target recipe's install image, not
        # from an unrelated host kernel or a sstate/manifest cache.
        image_positions = [i for i, part in enumerate(parts) if part == "image"]
        if len(image_positions) != 1:
            raise AbiError(f"expected exactly one BitBake image path for {name}")
        if "aic8800" not in parts[:image_positions[0]]:
            raise AbiError(f"module not from aic8800 target recipe: {name}")
        suffix = parts[image_positions[0] + 1:]
        # usrmerge distributions can stage nonarch modules under /usr/lib.
        # Only the two standard module roots are accepted, not arbitrary dirs.
        if suffix[:1] == ("usr",):
            suffix = suffix[1:]
        if len(suffix) < 4 or suffix[:2] != ("lib", "modules"):
            raise AbiError(f"not a target /lib/modules or /usr/lib/modules install: {name}")
        installed_kernel = suffix[2]
        if kernel_release is not None and installed_kernel != kernel_release:
            raise AbiError(f"{name}: module install release {installed_kernel} differs from actual kernel.release {kernel_release}")
        if not re.match(r"^7\.2\.13(?:[-+._A-Za-z0-9]*)$", installed_kernel):
            raise AbiError(f"unexpected kernel module install version: {installed_kernel}")

        verify_arm_elf(header_reader(path), name)
        if expected_compiler is not None:
            comment = comment_reader(path)
            comment_text = "\n".join(
                m.group(1) for m in re.finditer(r"^\s*\[\s*[0-9a-fA-F]+\]\s+(.*)$", comment, re.M)
            )
            if not comment_text.strip():
                raise AbiError(f"{name}: missing or empty ELF .comment")
            if not expected_compiler.strip() or not re.search(re.escape(expected_compiler) + r"(?=$|[\s(])", comment_text):
                raise AbiError(f"{name}: ELF .comment missing expected compiler {expected_compiler!r}")
            if "clang" in expected_compiler.lower() and re.search(r"(?i)\bGCC:", comment_text):
                raise AbiError(f"{name}: ELF .comment contains GCC when Clang expected")
        raw = reader(path)
        info = parse_modinfo(raw, name)
        vermagic = info.get("vermagic", "").strip()
        if not vermagic:
            raise AbiError(f"missing ELF .modinfo vermagic: {name}")
        if vermagic.split()[0] != installed_kernel:
            raise AbiError(f"vermagic/install kernel version mismatch for {name}: {vermagic!r} vs {installed_kernel!r}")
        all_versions.add(vermagic)
        report.append({
            "module": name,
            "installed_kernel": installed_kernel,
            "vermagic": vermagic,
            "depends": info.get("depends", ""),
            "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        })
    if len(all_versions) != 1:
        raise AbiError(f"AIC module vermagic differs across modules: {sorted(all_versions)}")

    by_module = {entry["module"]: entry for entry in report}
    depends = {
        name: {dep for dep in entry["depends"].split(",") if dep}
        for name, entry in by_module.items()
    }
    if "aic8800_bsp" not in depends["aic8800_fdrv.ko"]:
        raise AbiError("AIC WLAN fdrv must declare its aic8800_bsp modinfo dependency")
    if "aic8800_fdrv" in depends["aic8800_bsp.ko"]:
        raise AbiError("AIC BSP must not depend on its downstream WLAN fdrv module")

    # OE-Core's pinned module.bbclass installs Module.symvers from ${B} to
    # ${D}${includedir}/${BPN} (normally /usr/include/aic8800). This must
    # exist for downstream module build symbol/version compatibility.
    symvers_file = recipe_workdir / "image/usr/include/aic8800/Module.symvers"
    if not symvers_file.is_file() or symvers_file.is_symlink():
        raise AbiError("AIC Module.symvers missing from the same module build: check B=${S} and Kbuild M=${S}")
    if not symvers_file.resolve().is_relative_to(root):
        raise AbiError("AIC Module.symvers resolves outside the private build root")
    if symvers_file.stat().st_size == 0:
        raise AbiError("AIC Module.symvers is empty")
    # Exact public symbol identifiers from the pinned SDIO BSP. Check names,
    # not checksums or kernel address details. Only a full modprobe on the
    # target can prove that every symbol resolves and that the driver probes.
    symvers_entries = [line.split() for line in symvers_file.read_text().splitlines()]
    symvers_symbols = {parts[1] for parts in symvers_entries if len(parts) >= 4}
    essential = {"get_sdio_func", "aicbsp_set_subsys"}
    if not essential.issubset(symvers_symbols):
        raise AbiError(f"AIC Module.symvers missing BSP exports: {sorted(essential - symvers_symbols)}")
    for parts in symvers_entries:
        if len(parts) >= 4 and parts[1] in essential:
            # Kbuild may prefix the external module name with its build path.
            # A similarly named symbol exported by fdrv or vmlinux does not
            # satisfy the BSP -> FDRV provider contract.
            owner = Path(parts[2]).name.removesuffix(".ko")
            if owner != "aic8800_bsp":
                raise AbiError(f"AIC Module.symvers: BSP export {parts[1]} owned by {owner}")

    return {
        "machine": "v851se-yunlian", "inspection": "built ELF .modinfo only",
        "not_booted": True, "not_flashable": True,
        "matched_actual_kernel_release": kernel_release is not None,
        "expected_compiler": expected_compiler,
        "module_count": len(report), "modules": report,
        "module_symvers": {
            "installed": True,
            "exported_symbol_count": len(symvers_symbols),
            "required_bsp_exports": sorted(essential),
        },
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--kernel-release-file", type=Path,
                   help="optional actual target include/config/kernel.release, not a guessed version")
    p.add_argument("--expected-compiler", type=str, default=None,
                   help="fail closed unless every module .comment contains this substring")
    p.add_argument("--report", type=Path, required=True)
    args = p.parse_args()
    try:
        release = None
        if args.kernel_release_file is not None:
            if not args.kernel_release_file.is_file():
                raise AbiError("actual kernel.release file is missing")
            release = args.kernel_release_file.read_text().strip()
            if not release or any(character.isspace() for character in release):
                raise AbiError("actual kernel.release is empty or malformed")
        report = inspect_modules(args.root, kernel_release=release,
                                 expected_compiler=args.expected_compiler)
    except (AbiError, OSError) as exc:
        print(f"AIC8800 ABI inspection FAILED: {exc}", file=sys.stderr)
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Checked {report['module_count']} compiled AIC8800 modules against kernel vermagic (not device-tested)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
