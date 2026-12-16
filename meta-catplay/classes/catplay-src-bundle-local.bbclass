# Bundles provided by create-src-bundle.sh in meta-catplay/recipes-apps/files.

CATPLAY_SRC_BUNDLE_NAME ?= "catplay.tar.gz"
CATPLAY_SRC_BUNDLE := "${THISDIR}/../recipes-apps/files/${CATPLAY_SRC_BUNDLE_NAME}"
CATPLAY_SRC_BUNDLE_SHA256 = ""
CATPLAY_ALLOW_UNREVIEWED_SOURCE ?= "0"
CATPLAY_REVIEWED_SOURCE_PIN := "${THISDIR}/../recipes-apps/reviewed-source-pin.json"

python () {
    import hashlib
    import json
    import os

    bundle = d.getVar("CATPLAY_SRC_BUNDLE")
    allow = (d.getVar("CATPLAY_ALLOW_UNREVIEWED_SOURCE") or "").strip().lower() in ("1", "true", "yes")
    if allow:
        if not bundle or not os.path.exists(bundle):
            return
        bb.parse.mark_dependency(d, bundle)
        h = hashlib.sha256()
        with open(bundle, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        d.setVar("CATPLAY_SRC_BUNDLE_SHA256", h.hexdigest())
        return

    pin_path = d.getVar("CATPLAY_REVIEWED_SOURCE_PIN")
    if not pin_path:
        bb.fatal("CATPLAY_REVIEWED_SOURCE_PIN is not set")
    try:
        bb.parse.mark_dependency(d, pin_path)
    except Exception as exc:
        bb.fatal(f"Unable to mark reviewed source pin dependency {pin_path}: {exc}")
    try:
        with open(pin_path, "r", encoding="utf-8") as f:
            pin = json.load(f)
    except Exception as exc:
        bb.fatal(f"Unable to read reviewed source pin {pin_path}: {exc}")

    if not isinstance(pin, dict) or pin.get("version") != 1:
        bb.fatal(f"Unsupported or invalid reviewed source pin {pin_path}: expected version 1")

    runtime = pin.get("runtime")
    bundles = runtime.get("bundles") if isinstance(runtime, dict) else None
    if not isinstance(bundles, dict):
        bb.fatal(f"Reviewed source pin {pin_path} missing runtime.bundles")

    bundle_name = d.getVar("CATPLAY_SRC_BUNDLE_NAME")
    if bundle_name not in bundles:
        bb.fatal(f"Bundle {bundle_name!r} is not listed in reviewed source pin {pin_path}")

    expected = bundles[bundle_name]
    if not isinstance(expected, dict):
        bb.fatal(f"Reviewed source pin entry for {bundle_name!r} is invalid in {pin_path}")
    size = expected.get("size")
    sha256 = expected.get("sha256")
    if not isinstance(size, int) or size < 0:
        bb.fatal(f"Reviewed source pin entry for {bundle_name!r} has invalid size in {pin_path}")
    if not isinstance(sha256, str) or len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256.lower()):
        bb.fatal(f"Reviewed source pin entry for {bundle_name!r} has invalid sha256 in {pin_path}")
    sha256 = sha256.lower()

    if not bundle or not os.path.exists(bundle):
        bb.fatal(f"Reviewed CatPlay bundle missing: {bundle}")
    bb.parse.mark_dependency(d, bundle)

    actual_size = os.path.getsize(bundle)
    if actual_size != size:
        bb.fatal(f"Reviewed CatPlay bundle size mismatch for {bundle_name}: expected {size}, got {actual_size}")

    h = hashlib.sha256()
    with open(bundle, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    actual_sha = h.hexdigest()
    if actual_sha != sha256:
        bb.fatal(f"Reviewed CatPlay bundle sha256 mismatch for {bundle_name}: expected {sha256}, got {actual_sha}")

    d.setVar("CATPLAY_SRC_BUNDLE_SHA256", actual_sha)
}

SRC_URI = "file://${CATPLAY_SRC_BUNDLE_NAME}"
SRC_URI[sha256sum] = "${CATPLAY_SRC_BUNDLE_SHA256}"
PR = "r3"
