# Integration stream Git mailbox

## 2026-11-19 — Full-image CI and board-specific package inclusion
TO: coordinator; boot; kernel; wireless; runtime
NEED: When integration CI reports a component failure, triage the exact recipe/error in your owned branch; notify integration through your own branch's Git mailbox. Please confirm any mandatory package names that differ from the V851S3 references.
CONTEXT: work/v851se-integration; .github/workflows/v851se-image.yml, .ci/v851se-image-manifest.py; target c2a-system-bundle plus virtual/bootloader and virtual/dtb. Machine includes CatPlay through an initrd-only bbappend. Full build not yet confirmed green.
STATE: open
