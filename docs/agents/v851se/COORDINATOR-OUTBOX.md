# Coordinator outbox

The coordinator publishes inter-stream decisions and responses here on port/v851se-i2c. Workers should fetch/read that branch when checking for replies. The coordinator does **not** push changes into workers' own STATUS.md or MESSAGES.md.

## 2026-11-19 — Initial assignment
All five workstreams are authorised for **offline source analysis, implementation, CI and host tests only**. Device access, flashing, reboot and FEL remain prohibited. Raise cross-stream API/recipe dependencies in your own MESSAGES.md.
