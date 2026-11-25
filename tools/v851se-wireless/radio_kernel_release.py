"""Shared exact V851SE radio kernel release contract."""
import re
from pathlib import Path

LEGACY_RELEASE = "7.2.13"
MODULE_PATTERN = re.compile(r"^kernel-module-(?:aic8800-(?:bsp|fdrv|btlpm)|hci-uart)-(.+)$")


def validate_release(value: str) -> str:
    if not re.fullmatch(r"7\.2\.13(?:[-+._][A-Za-z0-9+._-]+)?", value) or len(value) > 128:
        raise ValueError("invalid V851SE kernel release")
    return value


def read_release(path: Path) -> str:
    if not path.is_file() or path.is_symlink():
        raise ValueError("missing regular kernel release file")
    return validate_release(path.read_text().removesuffix("\n"))


def discover_release(root: Path) -> str:
    paths = sorted(root.glob("tmp*/work-shared/v851se-yunlian/kernel-build-artifacts/include/config/kernel.release"))
    if len(paths) != 1:
        raise ValueError("expected one actual staged kernel.release")
    return read_release(paths[0])
