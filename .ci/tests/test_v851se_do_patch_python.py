"""Regression tests for Python-task do_patch appends/prepends.

`do_patch` is defined as a Python task in patch.bbclass. Appending a bare
shell body (`do_patch:append:v851se() { install ... }`) makes BitBake parse
the shell commands as Python and fail with a SyntaxError.
"""
import ast
import re
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BBAPPEND = ROOT / "meta-catplay/recipes-apps/catplay_git.bbappend"
LAYERS = (
    "meta-catplay",
    "meta-carlinkit",
    "meta-carlinkit-mini",
    "meta-sunxi",
    "meta-carplay",
)
TASK_HEADER = re.compile(
    r"^(?P<indent>[ \t]*)(?P<python>python[ \t]+)?"
    r"do_patch(?::[^\s(]+)?[ \t]*\(\)[ \t]*\{[ \t]*$"
)


def _task_blocks():
    """Yield (path, header, is_python, body) for every do_patch task block."""
    for layer in LAYERS:
        base = ROOT / layer
        if not base.is_dir():
            continue
        for pattern in ("*.bb", "*.bbappend", "*.inc", "*.bbclass"):
            for path in sorted(base.rglob(pattern)):
                lines = path.read_text(errors="surrogateescape").splitlines()
                index = 0
                while index < len(lines):
                    match = TASK_HEADER.match(lines[index])
                    if not match:
                        index += 1
                        continue
                    header = lines[index]
                    is_python = match.group("python") is not None
                    body = []
                    end = index + 1
                    while end < len(lines):
                        if lines[end].strip() == "}" and not lines[end].startswith(
                            (" ", "\t")
                        ):
                            break
                        body.append(lines[end])
                        end += 1
                    yield path, header, is_python, "\n".join(body)
                    index = end + 1


class DoPatchPythonTaskTests(unittest.TestCase):
    def test_do_patch_task_blocks_are_python(self):
        blocks = list(_task_blocks())
        self.assertTrue(blocks)
        for path, header, is_python, _body in blocks:
            with self.subTest(path=path.relative_to(ROOT), header=header):
                self.assertTrue(
                    is_python,
                    f"{path.relative_to(ROOT)}: {header!r} is shell syntax; "
                    "do_patch is a Python task and must use 'python do_patch...'",
                )

    def test_do_patch_python_bodies_parse_as_python(self):
        for path, header, is_python, body in _task_blocks():
            if not is_python:
                continue
            with self.subTest(path=path.relative_to(ROOT), header=header):
                ast.parse(textwrap.dedent(body))

    def test_catplay_has_no_do_patch_hook_or_packaged_logo(self):
        # The 98846868 bundle already carries the charcoal UI logo; the recipe
        # no longer appends a copy step or ships a separate PNG.
        blocks = [
            (header, is_python, body)
            for path, header, is_python, body in _task_blocks()
            if path == BBAPPEND
        ]
        self.assertEqual(blocks, [])
        text = BBAPPEND.read_text()
        self.assertNotIn("do_patch", text)
        self.assertNotIn("catplay-1147-logo.png", text)
        self.assertFalse(
            (ROOT / "meta-catplay/recipes-apps/files/catplay-1147-logo.png").exists()
        )

if __name__ == "__main__":
    unittest.main()
