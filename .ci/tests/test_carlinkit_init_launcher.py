"""Offline regression checks for the packaged SysV carlinkit-init launcher.

Machines that use SysV startup (for example v851se-yunlian, which has no
``init=/usr/bin/carlinkit_otalib`` override) bring in carlinkit-init through
MACHINE_FIRMWARE.  ``/etc/init.d/carlinkit-init`` must launch the ``init.sh``
that the same recipe installs, must fail closed when that entrypoint is
missing, and must propagate a failing entrypoint instead of reporting success.

No real service, ``carlinkit_otalib`` binary, hardware or boot is used: the
entrypoint is an inert shell stub in a temporary directory.
"""
from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
RECIPE = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-init/carlinkit-init_git.bb"
LAUNCHER = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-init/files/carlinkit-init.sh"
INNER = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-init/files/init.sh"

# nonarch_libdir is ${exec_prefix}/lib, i.e. /usr/lib, on this distro.
NONARCH_LIBDIR = "/usr/lib"


def launcher_init_dir(text):
    """Directory the launcher runs init.sh from, default or literal."""
    match = re.search(r"CARLINKIT_INIT_DIR:-([^}]+)\}", text)
    if match:
        return match.group(1)
    match = re.search(r"cd\s+(\S+)\s*&&", text)
    return match.group(1) if match else None


class LauncherPackagingTests(unittest.TestCase):
    def test_launcher_uses_the_directory_the_recipe_installs(self):
        recipe = RECIPE.read_text()
        target = re.search(r'^TARGET_DIR\s*=\s*"([^"]+)"', recipe, re.M).group(1)
        pn = re.search(r'^INITSCRIPT_NAME\s*=\s*"([^"]+)"', recipe, re.M).group(1)
        expected = target.replace("${nonarch_libdir}", NONARCH_LIBDIR).replace("${PN}", pn)
        self.assertEqual(expected.rstrip("/"), launcher_init_dir(LAUNCHER.read_text()).rstrip("/"))

    def test_inner_entrypoint_reaches_ultraboot(self):
        self.assertIn("carlinkit_otalib ultraboot", INNER.read_text())


class LauncherFixtureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.init_dir = Path(self.tmp.name) / "init"
        self.init_dir.mkdir()
        self.log = Path(self.tmp.name) / "carlinkit-init.log"

    def write_stub(self, exit_code):
        stub = self.init_dir / "init.sh"
        stub.write_text(
            "#!/bin/sh\n"
            'echo "inert stub ran"\n'
            f"exit {exit_code}\n"
        )
        stub.chmod(0o755)

    def run_start(self):
        env = dict(os.environ)
        env.update(
            CARLINKIT_INIT_DIR=str(self.init_dir),
            CARLINKIT_INIT_LOG=str(self.log),
        )
        return subprocess.run(
            ["/bin/sh", str(LAUNCHER), "start"],
            env=env, text=True, capture_output=True, check=False,
        )

    def test_present_entrypoint_is_launched(self):
        self.write_stub(0)
        result = self.run_start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.log.exists())
        self.assertIn("inert stub ran", self.log.read_text())

    def test_missing_entrypoint_fails_closed(self):
        result = self.run_start()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing", result.stderr.lower())
        self.assertIn(str(self.init_dir / "init.sh"), result.stderr)

    def test_failing_entrypoint_is_propagated(self):
        self.write_stub(7)
        result = self.run_start()
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertIn("7", result.stderr)
        self.assertIn("inert stub ran", self.log.read_text())


if __name__ == "__main__":
    unittest.main()
