# V851SE complete experimental Yocto image — offline CI

**Safety gate: NOT FLASHABLE / NO VERIFIED RECOVERY.** CI may compile
U-Boot, kernel/FIT, board DTB, EROFS CatPlay image, UBI persist image, and
generate an experimental build bundle. It never validates NAND layout, boot,
MFi secrets, AP/BT behavior, video/audio throughput, or physical recovery.
Do not convert these artifacts into a device update or GitHub Release.

## What actually builds

Workflow: [v851se-image.yml](../.github/workflows/v851se-image.yml).

- MACHINE=v851se-yunlian, DISTRO=c2a-musl.
- c2a-system-bundle: existing CatPlay image recipe, not a substitute
  smoke target. Its dependencies include c2a-initrd-image (immutable
  EROFS system containing CatPlay, the kernel's modules, Wi-Fi/BT userspace
  and AIC8800 firmware), c2a-system-image (minimal persistent UBI image),
  virtual kernel and FIT image/DTB.
- virtual/bootloader and virtual/dtb: explicitly compile the
  experimental board-specific bootloader and device tree; no installation.
- The V851SE-specific initrd bbappend enables catplay and
  catplay-g-iphone that the reference V851S3 machine added through a
  *different* machine configuration. It does not borrow the reference's
  NAND layout or OTA offsets.

The **bundle is not an update**. The machine does not inherit
flash-nand.conf or bundle/main.conf from the unrelated board.

## Reproduce

Use the workflow's checkout/pinned CatPlay engine revision and recursive
submodules; or on a suitably provisioned Linux/Docker host:

    git submodule update --init --recursive
    PIN_COMMIT=$(python3 -c "import json; print(json.load(open('meta-catplay/recipes-apps/reviewed-source-pin.json'))['runtime']['commit'])")
    git clone https://github.com/fowl2-bot/catplay catplay-source
    git -C catplay-source checkout "$PIN_COMMIT"
    python3 meta-catplay/scripts/stage-reviewed-source.py "$PWD/catplay-source" --output-dir meta-catplay/recipes-apps/files
    python3 .ci/check-v851se-config.py
    python3 -m unittest discover -s .ci/tests -p 'test_v851se_*.py' -v
    python3 .ci/build-fw.py --firmware-dir "$PWD" --alias v851se-local \
      --machine v851se-yunlian --reviewed-catplay --catplay-dir "$PWD/catplay-source" \
      --target c2a-system-bundle \
      --target virtual/bootloader --target virtual/dtb \
      --artifacts-output "$PWD/build/v851se-artifacts" \
      --artifacts-pattern 'tmp*/deploy/images/v851se-yunlian/*' \
      --artifacts-pattern 'tmp-c2a/v851se-yunlian/*'

Do not run as root. The build container is isolated by existing
build-fw.py and uses separate Docker volume names via --alias.
No device connection is needed. Expect a long first full build.

## CI cache and evidence

workflow_dispatch exposes cache_mode=warm|cold; push-triggered runs
default to warm. Warm imports per-machine sstate and shared downloads
from GitHub Actions cache, then saves incremental immutable snapshots.
Cold skips BitBake cache restores/saves (BuildKit still independently
caches the *container*, not Yocto tasks). The run and manifest identify
the mode. Caches improve performance; they are **not** proofs of
reproducibility.

Even on an unsuccessful build, the workflow uploads a 7-day report with
the BitBake log tail, exit code, machine, pinned source revisions,
submodule revisions, settings, timings and diagnostics. Successful builds
must additionally pass the artifact validator: selected V851SE DTB,
kernel FIT, EROFS and UBI signatures, compiled U-Boot output, package
manifest and installed CatPlay, USB gadget driver, AIC8800 firmware/driver,
hostapd, BlueZ and kernel modules. SHA-256 and sizes accompany every
exported file. A failure cannot be relabelled a green build by caching or
artifact extraction.

The public artifacts are GitHub **workflow run artifacts**, never GitHub
Releases. Each is explicitly marked NOT FLASHABLE. The full EROFS/UBI
images are built and hashed inside the runner but NOT uploaded: AIC8800
opaque radio firmware redistribution rights are unconfirmed, so only the
board DTB, kernel FIT, experimental U-Boot component and metadata may be
publicly downloaded. No stock/private NAND data, pairing secrets or
machine backups are copied to CI.

## Remaining validation gates

- Re-run from cold sources once the first genuine full-image build succeeds
  and compare recipe/task signatures, package versions and artifact hashes.
- Obtain fixes for compile issues from their branch owners; stage using
  disposable test worktrees only, not a port-branch merge.
- Hardware recovery and NAND geometry need separate evidence and approval.
- Wi-Fi AP/Bluetooth, host-side CarPlay, USB and boot remain untested on device.
