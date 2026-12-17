"""Offline Stage 6D contract checks for the V851SE overlay-init path.

ISSUE-437 assessed upstream Rust overlay initialization (``2a7765a``) against
the local V851SE persistence, identity, bootmark and recovery contracts.  The
recorded disposition is to keep the minimal static-C child started by
``boot_head()`` and reject an in-process PID1 overlay initializer until an
explicit supersession gate authorizes a same-path child replacement.

These checks are source-only: no compilation, mount, device, flash or boot is
performed.  They fail closed if the protected overlay-init blobs drift without
updating the protection manifest, or if the child-isolation boundary, fallback
logging, or ``c2a_no_ovl`` contract is silently changed.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]

OVERLAY_DIR = ROOT / "meta-carplay/recipes-core/c2a-overlay-init"
C_SOURCE = OVERLAY_DIR / "c2a-overlay-init.c"
SHELL_FALLBACK = OVERLAY_DIR / "c2a-overlay-init.sh"
RECIPE = ROOT / "meta-carplay/recipes-core/c2a-overlay-init_git.bb"
BOOTMARK = ROOT / "meta-carplay/classes/image-bootmark.bbclass"
DISTRO_CONF = ROOT / "meta-carplay/conf/distro/include/c2a/common.conf"
INITSCRIPTS_APPEND = ROOT / "meta-carplay/recipes-core/initscripts_%.bbappend"
OTAlib = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib"
BOOT_TAIL = OTAlib / "src/boot/boot_tail.rs"
MAIN_RS = OTAlib / "src/main.rs"
CARGO_TOML = OTAlib / "Cargo.toml"
PROTECTED_MANIFEST = (
    ROOT
    / "docs/agents/v851se/upstream-v0340/evidence/protected-source-blobs.tsv"
)

# Git blob IDs recorded in the ISSUE-419 protection manifest.
PROTECTED_OVERLAY_BLOBS = {
    "meta-carplay/recipes-core/c2a-overlay-init/c2a-overlay-init.c": (
        "4232d422e94be54c8dbd2e91fcd0b211221eee43"
    ),
    "meta-carplay/recipes-core/c2a-overlay-init/c2a-overlay-init.sh": (
        "5751a71320c91b633e735fb10287956ab97a405b"
    ),
    "meta-carplay/recipes-core/c2a-overlay-init_git.bb": (
        "5f0e7d38bff669a5f5b8b59c0ee34afbe75a3b49"
    ),
}


def git_blob_id(path: Path) -> str:
    data = path.read_bytes()
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def active_lines(source: str) -> str:
    """Drop whole-line comments so guards ignore commented-out alternatives."""
    return "\n".join(
        line for line in source.splitlines() if not line.lstrip().startswith(("# ", "//", "#"))
    )


def function_body(source: str, signature: str) -> str:
    """Return a brace-balanced C/Rust function body for a literal signature prefix."""
    start = source.index(signature)
    brace = source.index("{", start)
    depth = 0
    for index in range(brace, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[brace + 1 : index]
    raise AssertionError(f"unterminated function body for {signature}")


class OverlayInitProtectedBlobTests(unittest.TestCase):
    def test_manifest_and_protected_overlay_blobs_match(self) -> None:
        manifest: dict[str, str] = {}
        for line in PROTECTED_MANIFEST.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            blob_id, relpath = line.split("\t", 1)
            manifest[relpath] = blob_id

        for relpath, expected in PROTECTED_OVERLAY_BLOBS.items():
            with self.subTest(relpath=relpath):
                self.assertEqual(manifest.get(relpath), expected)
                self.assertEqual(git_blob_id(ROOT / relpath), expected)


class RecipeAndPackagingTests(unittest.TestCase):
    def test_default_is_static_c_child_with_shell_debug_fallback(self) -> None:
        recipe = RECIPE.read_text(encoding="utf-8")
        self.assertIn('C2A_OVERLAY_INIT_FAST ?= "1"', recipe)
        self.assertIn('INITSCRIPT_NAME = "c2a-overlay-init"', recipe)
        self.assertIn('INITSCRIPT_PARAMS = "start 03 S ."', recipe)
        self.assertIn("-static -Wall", recipe)
        self.assertIn("${UNPACKDIR}/c2a-overlay-init.c", recipe)
        self.assertIn(
            'install -Dm 0755 ${B}/c2a-overlay-init '
            '${D}/${sysconfdir}/init.d/c2a-overlay-init',
            recipe,
        )
        self.assertIn(
            'install -Dm 0755 ${S}/c2a-overlay-init.sh '
            '${D}/${sysconfdir}/init.d/c2a-overlay-init',
            recipe,
        )
        self.assertIn('if [ "${C2A_OVERLAY_INIT_FAST}" = "1" ]; then', recipe)

    def test_shell_fallback_is_not_an_equivalent_fast_path(self) -> None:
        shell = SHELL_FALLBACK.read_text(encoding="utf-8")
        self.assertIn("pivot_root /run/newroot /run/newroot/old_root", shell)
        # The debug shell path omits no-overlay handling, fresh devtmpfs, and
        # the capped per-volume tmpfs layout; it must never become the default.
        self.assertNotIn("c2a_no_ovl", shell)
        self.assertNotIn("devtmpfs", active_lines(shell))
        self.assertNotIn("size=4M", shell)

    def test_bootmark_skip_and_package_wiring_are_preserved(self) -> None:
        bootmark = BOOTMARK.read_text(encoding="utf-8")
        self.assertIn('script.endswith("etc/init.d/c2a-overlay-init")', bootmark)
        self.assertIn("c2a-overlay-init", DISTRO_CONF.read_text(encoding="utf-8"))
        self.assertIn(
            'RDEPENDS:${PN} += "c2a-overlay-init"',
            INITSCRIPTS_APPEND.read_text(encoding="utf-8"),
        )


class BootFlowIsolationTests(unittest.TestCase):
    def test_overlay_init_runs_as_discarded_child_not_in_process_pid1(self) -> None:
        boot_tail = BOOT_TAIL.read_text(encoding="utf-8")
        self.assertIn(
            'let _ = SystemUtil::exec("/etc/init.d/c2a-overlay-init", &["start"]);',
            boot_tail,
        )
        # Reject upstream 2a7765a's in-process initializer until an explicit
        # Stage-6 supersession replaces the protected blobs and this test.
        for source in OTAlib.rglob("*.rs"):
            text = source.read_text(encoding="utf-8")
            self.assertNotIn("overlay_init::init", text, str(source))
            self.assertNotIn("mod overlay_init", text, str(source))

    def test_pid1_boots_overlay_before_forking_persist_boot_flow(self) -> None:
        main_rs = MAIN_RS.read_text(encoding="utf-8")
        pid1_block = function_body(main_rs, "unsafe extern \"C\" fn main")
        self.assertIn("if SystemUtil::getpid() == 1", pid1_block)
        self.assertLess(
            pid1_block.index("BootUltra::boot_head();"),
            pid1_block.index("let pid = unsafe { libc::fork() };"),
        )
        self.assertIn("BootUltra::boot_early();", pid1_block)
        self.assertIn("BootUltra::boot_late();", pid1_block)
        self.assertIn("unsafe { libc::_exit(0) };", pid1_block)

    def test_abort_panic_mode_makes_in_process_pid1_panic_fatal(self) -> None:
        cargo = CARGO_TOML.read_text(encoding="utf-8")
        self.assertIn('panic = "abort"', cargo)
        main_rs = MAIN_RS.read_text(encoding="utf-8")
        self.assertIn('#[cfg(panic = "abort")]', main_rs)
        self.assertIn("unsafe { libc::_exit(1) }", main_rs)


class OverlayInitFastPathContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = C_SOURCE.read_text(encoding="utf-8")

    def test_kmsg_logging_keeps_stderr_fallback(self) -> None:
        kmsg_log = function_body(self.source, "static void kmsg_log")
        self.assertIn('open("/dev/kmsg", O_WRONLY | O_CLOEXEC)', kmsg_log)
        self.assertIn("warnf(", kmsg_log)
        warnf = function_body(self.source, "static void warnf")
        self.assertIn("vfprintf(stderr", warnf)

    def test_no_overlay_token_and_mount_layout(self) -> None:
        main_body = function_body(self.source, "int main")
        self.assertIn('cmdline_has_flag("c2a_no_ovl")', main_body)
        self.assertIn(
            '"lowerdir=/,upperdir=/run/upper,workdir=/run/work"', main_body
        )
        self.assertIn('copy_dir_contents("/etc/.", "/run/etc-copy")', main_body)
        self.assertIn('mount("/", "/run/newroot", NULL, MS_BIND, NULL)', main_body)
        for size in ("size=2M", "size=4M", "size=8M"):
            self.assertIn(size, main_body)
        self.assertIn('"mode=0755,size=4M"', main_body)
        self.assertIn('"mode=1777"', main_body)

    def test_pivot_and_mount_moves_stay_pivot_gated(self) -> None:
        main_body = function_body(self.source, "int main")
        pivot = main_body.index(
            "syscall(SYS_pivot_root, \"/run/newroot\", \"/run/newroot/old_root\")"
        )
        else_branch = main_body.index("} else {", pivot)
        move_sys = main_body.index(
            'mount("/old_root/sys", "/sys", NULL, MS_MOVE, NULL)'
        )
        move_proc = main_body.index(
            'mount("/old_root/proc", "/proc", NULL, MS_MOVE, NULL)'
        )
        self.assertLess(pivot, else_branch)
        self.assertLess(else_branch, move_sys)
        self.assertLess(else_branch, move_proc)
        # /dev move remains deliberately commented out; devtmpfs is remounted.
        self.assertNotIn('mount("/old_root/dev"', active_lines(main_body))
        self.assertIn('mount("devtmpfs", "/dev", "devtmpfs"', main_body)

    def test_devpts_dmesg_cap_poll_and_continue_on_error(self) -> None:
        main_body = function_body(self.source, "int main")
        self.assertIn('mount("devpts", "/dev/pts", "devpts", 0, "gid=5,mode=620")',
                      main_body)
        self.assertIn("DMESG_BUFSIZE = 131072", main_body)
        self.assertIn("static char dmesg_buf[DMESG_BUFSIZE];", main_body)
        self.assertIn("for (int i = 0; i < 200; i++)", main_body)
        self.assertIn("usleep(10000);", main_body)
        # Service failures are logged and tolerated; main returns 0 for both
        # the usage path and successful/partially-failed startup.
        self.assertNotIn("return 1;", main_body)
        self.assertNotIn("exit(", main_body)


if __name__ == "__main__":
    unittest.main()
