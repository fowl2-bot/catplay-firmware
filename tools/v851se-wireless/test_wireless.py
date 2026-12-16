"""Offline-only AIC8800D80 source/packaging contract tests.

Does not access any radio, USB device, kernel module, or private vendor dump.
Optional AIC8800_SOURCE points to an independently fetched pinned public SDK.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import shutil
import unittest

ROOT = Path(__file__).resolve().parents[2]
RECIPE = ROOT / "meta-carplay/recipes-radio/drivers/aic8800_git.bb"
UPSTREAM_REV = "6e076049b719ac2ff7ce5c92786a680407b11cdb"
FAMILY_DIR = "src/SDIO/driver_fw/fw"
FIRMWARE_PREFIX = "/lib/firmware/aic8800_fw/SDIO/aic8800D80/"


def d80_files(recipe: str) -> set[str]:
    value = re.search(r'^AIC_D80_RUNTIME_FIRMWARE\s*=\s*"(.*?)"', recipe, re.M | re.S)
    if not value:
        raise ValueError("missing AIC_D80_RUNTIME_FIRMWARE")
    names = set(value.group(1).replace("\\\n", " ").split())
    if not names or not all(re.fullmatch(r"[A-Za-z0-9_.-]+\.bin", n) for n in names):
        raise ValueError("invalid D80 runtime firmware manifest")
    return names


def shipped_d80_files(recipe: str) -> set[str]:
    value = re.search(r'^FILES:\$\{PN\}-fw-aic8800d80\s*=\s*"(.*?)"', recipe, re.M | re.S)
    if not value:
        raise ValueError("missing D80 package manifest")
    return set(re.findall(r'/aic8800D80/([A-Za-z0-9_.-]+\.bin)', value.group(1)))


def install_script(recipe: str, firmware_dir: Path, dest: Path) -> str:
    block = re.search(r'^do_install:append\(\)\s*\{(.*?)^\}', recipe, re.M | re.S)
    if not block:
        raise ValueError("missing firmware installation")
    script = block.group(1)
    variables = {
        "${FIRMWARE_DIR}": str(firmware_dir),
        "${AIC_D80_RUNTIME_FIRMWARE}": " ".join(sorted(d80_files(recipe))),
        "${nonarch_base_libdir}": "/lib",
        "${D}": str(dest),
    }
    for key, value in variables.items():
        script = script.replace(key, value)
    if re.search(r"\$\{[A-Z_]+\}", script):
        raise ValueError("unknown BitBake variable in installation script")
    return script


def run_install(recipe: str, firmware_dir: Path, dest: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", "-eu", "-c", install_script(recipe, firmware_dir, dest)],
        text=True,
        capture_output=True,
        check=False,
    )


class WirelessRecipeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.recipe = RECIPE.read_text()

    def test_pinned_revision_and_no_qa_suppression(self) -> None:
        self.assertIn('SRCREV = "' + UPSTREAM_REV + '"', self.recipe)
        self.assertNotIn("INSANE_SKIP:${PN}", self.recipe)
        self.assertIn("inherit module", self.recipe)
        self.assertIn("EXTRA_OEMAKE", self.recipe)
        self.assertIn('B = "${S}"', self.recipe)
        self.assertIn('M=${S}', self.recipe)
        self.assertNotIn("|| (echo", self.recipe)

    def test_manifest_matches_package_and_runtime(self) -> None:
        required = d80_files(self.recipe)
        self.assertEqual(required, shipped_d80_files(self.recipe))
        boot = (ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_platform.rs").read_text()
        runtime_paths = set(re.findall(r'"(/lib/firmware/aic8800_fw/SDIO/aic8800D80/[^"\n]+\.bin)"', boot))
        self.assertEqual({FIRMWARE_PREFIX + name for name in required}, runtime_paths)
        self.assertIn('aic8800-fw-aic8800d80', (ROOT / 'meta-sunxi/conf/machine/include/v851s3/shared.conf').read_text())

    def test_hostapd_ap_contract(self) -> None:
        templates = (ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/hostapd/hostapd_templates.rs").read_text()
        ultra = templates.split("pub const HOSTAPD_ULTRA:", 1)[1].split("pub const HOSTAPD_IMX:", 1)[0]
        for entry in ('"interface=wlan0"', '"driver=nl80211"', '"wpa=2"', '"rsn_pairwise=CCMP"'):
            self.assertIn(entry, ultra)
        formatter = (ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/hostapd/hostapd_formatter.rs").read_text()
        self.assertIn('line.starts_with("wpa_passphrase=")', formatter)
        self.assertIn('line.starts_with("ssid=")', formatter)

    def test_staged_firmware_exact_and_nonexecutable(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "fw"
            for family in ("aic8800", "aic8800D80X2", "aic8800DC"):
                directory = source / family
                directory.mkdir(parents=True)
                (directory / "test.bin").write_bytes(b"fixture")
            d80 = source / "aic8800D80"
            d80.mkdir()
            for filename in d80_files(self.recipe):
                (d80 / filename).write_bytes(b"firmware-fixture")
            (d80 / "unused-ipc-or-sdio-bt.bin").write_bytes(b"excluded")
            (source / "aic8800D80N").mkdir()
            (source / "aic8800D80N" / "unused.bin").write_bytes(b"excluded")
            dest = root / "dest"
            installed = run_install(self.recipe, source, dest)
            self.assertEqual(0, installed.returncode, installed.stderr)
            actual = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}
            wanted = {"lib/firmware/aic8800_fw/SDIO/aic8800D80/" + n for n in d80_files(self.recipe)}
            wanted |= {"lib/firmware/aic8800_fw/SDIO/" + family + "/test.bin" for family in ("aic8800", "aic8800D80X2", "aic8800DC")}
            self.assertEqual(wanted, actual)
            for p in dest.rglob("*.bin"):
                self.assertEqual(0o644, p.stat().st_mode & 0o777)

    def test_missing_d80_blob_fails_install(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "fw" / "aic8800D80"
            source.mkdir(parents=True)
            missing = run_install(self.recipe, source.parent, Path(temp) / "out")
            self.assertNotEqual(0, missing.returncode, "missing firmware must fail the recipe")

    def test_wireless_abi_ci_keeps_checksum_validation_and_armv7_provider_local(self) -> None:
        workflow = (ROOT / ".github/workflows/v851se-wireless.yml").read_text()
        # Restored downloads must be checked before they are loaded into the
        # BitBake Docker volume. Never disable BitBake's own checksum gate.
        restore = workflow.index("- name: Restore Yocto downloads")
        verify = workflow.index("- name: Preflight pinned zlib source archive")
        import_cache = workflow.index("- name: Import caches into an isolated wireless builder")
        self.assertLess(restore, verify)
        self.assertLess(verify, import_cache)
        self.assertIn('bash .ci/v851se-seed-zlib.sh "$RUNNER_TEMP/yocto-cache/downloads"', workflow)
        seed_script = (ROOT / ".ci/v851se-seed-zlib.sh").read_text()
        self.assertIn("sha256sum -c --status", seed_script)
        self.assertIn("bb329a0a2cd0274d05519d61c667c062e06990d72e125ee2dfa8de64f0119d16", seed_script)
        self.assertIn("https://github.com/madler/zlib/releases/download/v1.3.2/", seed_script)
        self.assertIn('MACHINEOVERRIDES:append = ":armv7ve"', workflow)
        self.assertIn('PREFERRED_PROVIDER_libgcc:v851se = "compiler-rt"', workflow)
        self.assertIn('--config-dir "$RUNNER_TEMP/wireless-bitbake-config"', workflow)
        self.assertIn('RM_WORK_EXCLUDE:append = " aic8800 aic8800-nvram"', workflow)
        # Retention alone is insufficient when sstate restored a package from
        # a previous build with no install image left. Force these two only.
        self.assertIn('--unglitch-recipe aic8800', workflow)
        self.assertIn('--unglitch-recipe aic8800-nvram', workflow)
        self.assertEqual(2, workflow.count('--unglitch-recipe '))
        orchestrator = (ROOT / '.ci/main.py').read_text()
        self.assertIn('"-f", "-c", "cleansstate", recipe', orchestrator)
        self.assertNotIn('INHERIT:remove = "rm_work"', workflow)
        self.assertIn('INHERIT += "rm_work',
                      (ROOT / "meta-carplay/conf/local/include/c2a/common.conf").read_text())
        self.assertNotIn('BB_STRICT_CHECKSUM = "0"', workflow)
        self.assertNotIn("SRC_URI[sha256sum]", workflow)

    def test_abi_ci_generates_required_catplay_parse_inputs(self) -> None:
        workflow = (ROOT / ".github/workflows/v851se-wireless.yml").read_text()
        pin = json.loads((ROOT / "meta-catplay/recipes-apps/reviewed-source-pin.json").read_text())
        runtime_commit = pin["runtime"]["commit"]
        self.assertRegex(runtime_commit, r"^[0-9a-f]{40}$")
        # CI must stage CatPlay bundles from the reviewed manifest, not a hardcoded mutable ref.
        self.assertIn("reviewed-source-pin.json", workflow)
        self.assertIn("steps.reviewed-pin.outputs.runtime_commit", workflow)
        self.assertIn('python3 meta-catplay/scripts/stage-reviewed-source.py "$GITHUB_WORKSPACE/catplay-source" --output-dir meta-catplay/recipes-apps/files', workflow)
        self.assertIn("--reviewed-catplay", workflow)
        self.assertIn('--catplay-dir "$GITHUB_WORKSPACE/catplay-source"', workflow)
        self.assertNotIn("121702b6d6f92d508a426461cb44cfc10282a5a8", workflow)
        self.assertNotIn('bash meta-catplay/scripts/create-src-bundle.sh "$GITHUB_WORKSPACE/catplay-source"', workflow)
        self.assertIn("test -s \"meta-catplay/recipes-apps/files/$bundle\"", workflow)
        self.assertIn("if: github.event_name == 'workflow_dispatch'", workflow)
        for target in ("aic8800", "hostapd", "bluez5", "busybox", "aic8800-nvram"):
            self.assertIn(f"--target {target}", workflow)
        self.assertNotIn("--target catplay", workflow)
        self.assertNotIn("--artifacts-pattern", workflow)
        self.assertIn("catplay-bitbake-${ALIAS}-cache", workflow)
        self.assertIn("--root /cache/build", workflow)
        self.assertIn("src=$GITHUB_WORKSPACE/tools/v851se-wireless,dst=/verify,readonly", workflow)
        self.assertIn("dst=/cache,readonly", workflow)
        self.assertIn("python3 /verify/check_module_abi.py", workflow)
        self.assertIn("python3 /verify/check_package_contents.py", workflow)
        self.assertIn("--report /report/aic8800-package-contents.json", workflow)
        self.assertIn("--nvram-reference /nvram-reference", workflow)
        self.assertIn("dst=/nvram-reference,readonly", workflow)
        self.assertIn("--report /report/aic8800-module-abi.json", workflow)
        self.assertIn("python3 /verify/check_runtime_pkgdata.py", workflow)
        self.assertIn("--report /report/aic8800-runtime-pkgdata.json", workflow)
        self.assertEqual(3, workflow.count("if: steps.compile.outcome == 'success'"))
        self.assertIn("v851se-wireless-text-diagnostics", workflow)
        self.assertNotIn("--pack-artifacts", workflow)

    def test_nvram_package_installs_only_runtime_configs(self) -> None:
        nvram_recipe = (ROOT / "meta-carplay/recipes-radio/firmware/aic8800-nvram_git.bb").read_text()
        files = re.search(r'^AIC_D80_CONFIG_FILES\s*=\s*"([^"]+)"', nvram_recipe, re.M)
        self.assertIsNotNone(files)
        expected = {"aic_userconfig_8800d80.txt", "aic_rf_calib.bin"}
        self.assertEqual(expected, set(files.group(1).split()))
        self.assertNotIn('FILES:${PN} += "/"', nvram_recipe)
        ship = re.search(r'^FILES:\$\{PN\}\s*=\s*"(.*?)"', nvram_recipe, re.M | re.S)
        self.assertIsNotNone(ship)
        self.assertEqual(expected, set(re.findall(r'/aic8800D80/([A-Za-z0-9_.-]+)', ship.group(1))))
        self.assertFalse(expected & d80_files(self.recipe), "runtime blobs must have disjoint package owners")

        match = re.search(r'^do_install\(\)\s*\{(.*?)^\}', nvram_recipe, re.M | re.S)
        self.assertIsNotNone(match)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            src = root / "src"
            src.mkdir()
            for name in expected:
                (src / name).write_bytes(b"only-synthetic-fixture")
            # Files accidentally present in ${S} must not leak into package.
            (src / "forgotten-firmware.bin").write_bytes(b"excluded")
            (src / "aic_userconfig_8800d80_US.txt").write_bytes(b"excluded")
            def install() -> subprocess.CompletedProcess[str]:
                script = match.group(1)
                for key, value in {
                    "${AIC_D80_CONFIG_FILES}": " ".join(sorted(expected)),
                    "${S}": str(src),
                    "${D}": str(root / "dest"),
                    "${nonarch_base_libdir}": "/lib",
                }.items():
                    script = script.replace(key, value)
                self.assertNotIn("${D}", script)
                self.assertNotIn("${S}", script)
                return subprocess.run(["sh", "-eu", "-c", script], text=True, capture_output=True)
            result = install()
            self.assertEqual(0, result.returncode, result.stderr)
            deployed = {p.name for p in (root / "dest/lib/firmware/aic8800_fw/SDIO/aic8800D80").iterdir()}
            self.assertEqual(expected, deployed)
            for file in (root / "dest/lib/firmware/aic8800_fw/SDIO/aic8800D80").iterdir():
                self.assertEqual(0o644, file.stat().st_mode & 0o777)
            (src / "aic_rf_calib.bin").unlink()
            self.assertNotEqual(0, install().returncode, "missing radio calibration must fail package")

    def test_wireless_userspace_and_image_dependencies_are_declared(self) -> None:
        distro = (ROOT / "meta-carplay/conf/distro/include/c2a/common.conf").read_text()
        for package in ("busybox", "bluez5", "dbus", "hostapd", "wireless-regdb-static"):
            self.assertRegex(distro, rf"(?m)^\s+{re.escape(package)} ")
        image = (ROOT / "meta-carplay/classes/c2a-x-ro.bbclass").read_text()
        self.assertIn("${MACHINE_FIRMWARE}", image)
        self.assertIn("kernel-modules", image)
        machine = (ROOT / "meta-sunxi/conf/machine/include/v851s3/shared.conf").read_text()
        for package in ("aic8800", "aic8800-fw-aic8800d80", "aic8800-nvram"):
            self.assertIn(package, machine)
        # OE-Core module.bbclass makes the empty aic8800 PN depend on all
        # auto-split kernel-module-* subpackages. A full image must still prove
        # that the effective dependency resolver installs those exact modules.
        self.assertIn('ALLOW_EMPTY:${PN} = "1"', self.recipe)
        radio = (ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_radio.rs").read_text()
        for token in ('"aic8800_fdrv"', '"hci_uart"', '"wlan0"', 'Udhcpd::start(UdhcpdMode::Wlan)'):
            self.assertIn(token, radio)
        dhcp = (ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/udhcpd/udhcpd_boot.rs").read_text()
        for token in ('"wlan0"', '"192.168.50.100"', '"192.168.50.200"', '"/usr/sbin/udhcpd"'):
            self.assertIn(token, dhcp)

    def test_bluetooth_and_sdio_contract_is_declared(self) -> None:
        config = (ROOT / "meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig").read_text()
        for option in ("CONFIG_CFG80211=y", "CONFIG_BT_HCIUART=m", "CONFIG_BT_HCIUART_SERDEV=y", "CONFIG_BT_HCIUART_AIC=y"):
            self.assertIn(option, config)
        patch = (ROOT / "meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/bluetooth/0002-bluetooth-add-basic-HCI-driver-for-AIC8800.patch").read_text()
        self.assertIn('compatible = "aic,aic-bt"', patch)
        board = (ROOT / "meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts").read_text()
        for entry in ("&mmc1", "mmc-pwrseq = <&wifi_pwrseq>", 'compatible = "aic,aic-bt"'):
            self.assertIn(entry, board)


@unittest.skipUnless(os.environ.get("AIC8800_SOURCE"), "optional pinned public vendor source not provided")
class PinnedVendorSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = Path(os.environ["AIC8800_SOURCE"]).resolve()
        actual = subprocess.check_output(["git", "-C", str(cls.root), "rev-parse", "HEAD"], text=True).strip()
        if actual != UPSTREAM_REV:
            raise AssertionError(f"vendor revision mismatch: {actual}")

    def test_runtime_firmware_present_in_pinned_vendor_source(self) -> None:
        src = self.root / FAMILY_DIR / "aic8800D80"
        for filename in d80_files(RECIPE.read_text()):
            p = src / filename
            self.assertTrue(p.is_file() and p.stat().st_size > 0, str(p))

    def test_vendor_ap_callbacks_and_concurrency_metadata(self) -> None:
        src = self.root / "src/SDIO/driver_fw/driver/aic8800/aic8800_fdrv/rwnx_main.c"
        text = src.read_text()
        for callback in (".start_ap = rwnx_cfg80211_start_ap", ".stop_ap = rwnx_cfg80211_stop_ap", "BIT(NL80211_IFTYPE_AP)", "wiphy->iface_combinations"):
            self.assertIn(callback, text)
        makefile = (src.parent / 'Makefile').read_text()
        self.assertIn('CONFIG_SDIO_SUPPORT =y', makefile)
        self.assertIn('CONFIG_SDIO_BT=n', makefile)

    def test_64m_bsp_prealloc_txq_off_patch_and_memory_budget(self) -> None:
        base = self.root / "src/SDIO/driver_fw/driver/aic8800"
        patch = ROOT / "meta-carplay/recipes-radio/drivers/aic8800/bsp-prealloc-txq-off.patch"
        self.assertIn("file://bsp-prealloc-txq-off.patch", RECIPE.read_text())
        root_make = (base / "Makefile").read_text()
        fdrv_make = (base / "aic8800_fdrv/Makefile").read_text()
        self.assertIn("export CONFIG_PREALLOC_TXQ = y", root_make)
        self.assertIn("CONFIG_PREALLOC_TXQ ?= y", fdrv_make)
        with tempfile.TemporaryDirectory() as td:
            subdir = Path(td) / "aic8800_bsp"
            subdir.mkdir()
            dest = subdir / "Makefile"
            shutil.copy2(base / "aic8800_bsp/Makefile", dest)
            self.assertIn("CONFIG_PREALLOC_TXQ = y", dest.read_text())
            check = subprocess.run(["git", "apply", "--check", str(patch)],
                                   cwd=td, capture_output=True, text=True)
            self.assertEqual(0, check.returncode, check.stderr)
            applied = subprocess.run(["git", "apply", str(patch)],
                                     cwd=td, capture_output=True, text=True)
            self.assertEqual(0, applied.returncode, applied.stderr)
            fixed = dest.read_text()
            self.assertIn("CONFIG_PREALLOC_TXQ ?= n", fixed)
            self.assertNotIn("CONFIG_PREALLOC_TXQ = y", fixed)
            self.assertIn("ccflags-$(CONFIG_PREALLOC_TXQ) += -DCONFIG_PREALLOC_TXQ", fixed)
            self.assertIn("$(MODULE_NAME)-$(CONFIG_PREALLOC_TXQ)", fixed)
        # Separately known static pool is 98,304 bytes, not a bound on
        # the driver's total RAM or dynamic allocations at runtime.
        bsp = (base / "aic8800_bsp/aic_bsp_driver.c").read_text()
        match = re.search(r'\{AIC_RESV_MEM_TXDATA, (\d+)\*(\d+),', bsp)
        self.assertIsNotNone(match)
        bytes_reserved = int(match.group(1)) * int(match.group(2))
        self.assertEqual(98304, bytes_reserved)
        self.assertLessEqual(bytes_reserved, 256 * 1024)

    def test_expected_aic8800_module_outputs_are_declared(self) -> None:
        # The module recipe's empty PN depends on OE-Core auto-split modules.
        # Assert what Kbuild actually requests; this is NOT vermagic proof.
        base = self.root / "src/SDIO/driver_fw/driver/aic8800"
        makefile = (base / "Makefile").read_text()
        for option, mod in (
            ("CONFIG_AIC_WLAN_SUPPORT", "aic8800_bsp"),
            ("CONFIG_AIC8800_WLAN_SUPPORT", "aic8800_fdrv"),
            ("CONFIG_AIC8800_BTLPM_SUPPORT", "aic8800_btlpm"),
        ):
            self.assertRegex(makefile, rf"(?m)^{re.escape(option)}\s*:=\s*m$")
            self.assertIn(f"{mod}/", makefile)
            self.assertIn(f"{mod}/{mod}.ko", makefile)
        fdrv = (base / "aic8800_fdrv/Makefile").read_text()
        bsp = (base / "aic8800_bsp/Makefile").read_text()
        self.assertIn("CONFIG_SDIO_BT=n", fdrv)
        self.assertIn("CONFIG_SDIO_BT = n", bsp)
        # AIC BSP provides BT firmware upload over SDIO while hci_uart
        # handles the separate UART transport; no SDIO BT data module claimed.

    def test_he_radiotap_zero_init_backport_applies(self) -> None:
        patch = ROOT / "meta-carplay/recipes-radio/drivers/aic8800/he-radiotap-zero-init.patch"
        self.assertIn("file://he-radiotap-zero-init.patch", RECIPE.read_text())
        src = self.root / "src/SDIO/driver_fw/driver/aic8800/aic8800_fdrv/rwnx_rx.c"
        self.assertIn("struct ieee80211_radiotap_he he;", src.read_text())
        with tempfile.TemporaryDirectory() as td:
            dest_dir = Path(td) / "aic8800_fdrv"
            dest_dir.mkdir()
            dest = dest_dir / "rwnx_rx.c"
            shutil.copy2(src, dest)
            command = ["git", "apply", str(patch)]
            check = subprocess.run(["git", "apply", "--check", str(patch)], cwd=td,
                                   capture_output=True, text=True)
            self.assertEqual(0, check.returncode, check.stderr)
            result = subprocess.run(command, cwd=td, capture_output=True, text=True)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn("struct ieee80211_radiotap_he he = {};", dest.read_text())
            self.assertNotIn("struct ieee80211_radiotap_he he;", dest.read_text())

    def test_logger_name_security_backport_applies_to_pinned_vendor(self) -> None:
        # Backport of upstream ronnyf commits abca4eb18256 and d5ac2e268db5;
        # exercise the actual patch instead of pretending to compile a module.
        patch = ROOT / "meta-carplay/recipes-radio/drivers/aic8800/logger-ring-name-safety.patch"
        recipe = RECIPE.read_text()
        self.assertIn("file://logger-ring-name-safety.patch", recipe)
        src = self.root / "src/SDIO/driver_fw/driver/aic8800/aic8800_fdrv/aic_vendor.c"
        original = src.read_text()
        self.assertEqual(2, original.count("strcpy(rb.name, nla_data(iter));"))
        with tempfile.TemporaryDirectory() as td:
            dest_dir = Path(td) / "aic8800_fdrv"
            dest_dir.mkdir()
            dest = dest_dir / "aic_vendor.c"
            shutil.copy2(src, dest)
            def apply(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(["git", "apply", *args, str(patch)], cwd=td,
                                      capture_output=True, text=True)
            check = apply("--check")
            self.assertEqual(0, check.returncode, check.stderr)
            result = apply()
            self.assertEqual(0, result.returncode, result.stderr)
            secured = dest.read_text()
            self.assertEqual(2, secured.count("struct wifi_ring_buffer_status rb = {};"))
            self.assertEqual(2, secured.count("nla_strscpy((char *)rb.name, iter, sizeof(rb.name));"))
            self.assertNotIn("strcpy(rb.name, nla_data(iter));", secured)
            # Fail closed when the vendor baseline has drifted: don't silently
            # treat a now-unapplicable security patch as validated.
            self.assertNotEqual(0, apply("--check").returncode)

    def test_bt_patch_firmware_selection_and_vendor_path(self) -> None:
        base = self.root / "src/SDIO/driver_fw/driver/aic8800/aic8800_bsp"
        data = (base / "aic_bsp_main.c").read_text()
        for name in ("fw_patch_table_8800d80_u02.bin", "fw_adid_8800d80_u02.bin", "fw_patch_8800d80_u02.bin"):
            self.assertIn(name, data)
        patch = (self.root / "debian/patches/fix-sdio-firmware-path.patch").read_text()
        self.assertIn(FIRMWARE_PREFIX.rstrip('/'), patch)
