# ISSUE-231 — pressure-aware Yocto shared-cache dry-run (25 November 2026)

## Memory policy clarified by user

**Low `SwapFree` alone is neither current memory pressure nor a reason to veto BitBake.** A healthy host may have almost all of its swap used while abundant `MemAvailable` RAM and negligible `/proc/pressure/memory` PSI stall time remain. Avoid language such as “blocked due to low free swap” without actual observed pressure. Swap availability should be assessed in the context of pressure developing, not used as an unconditional preflight gate.

For bounded work, independently monitor:

- `/proc/pressure/memory`: `some` and `full` `avg10` / `avg60`, focusing on sustained stalls, and trend instead of a single short spike.
- `MemAvailable` and change over time; use an explicit RAM reserve that fits the specific task.
- Disk free space/scratch caps, expected build concurrency, current BitBake ownership and a hard wall-time limit; these remain independent safety guards.
- **Only when memory is under real pressure**, assess remaining swap alongside RAM/PSI as an additional resource-exhaustion signal. Swap occupancy alone is not a stop trigger.

Older build wrappers in local scratch include unconditional `swap < threshold` checks. They are **historical, not safe entry points for new work**; several still invoke retired Rhizome `tools/workq.py` instead of `orch`. The newer `*-pressure-aware.sh` and `*-psi60.sh` scripts remove the unconditional free-swap cut and combine swap with RAM/PSI conditions, but some still contain obsolete Rhizome leases; they likewise need `orch` migration before any execution. Do not blindly patch/run archived experiment scripts or bypass current host leases just to avoid a swap check.

## Actual shared-cache bounded dry-run

`ISSUE-230` created the canonical shared `DL_DIR=/data/workspace/v851se-yocto-cache/downloads` and `SSTATE_DIR=/data/workspace/v851se-yocto-cache/sstate-cache`. Both original kernel and ISSUE87 integration `bitbake -e` global config had already passed. This trial uses the *integration* build root with offline flags preserved, one-job host environment matching historical guarded BitBake invocations, and `timeout -k 4 110 nice -n 15 bitbake -n -c package catplay-g-iphone`; **`-n` is dry-run, does not execute recipe tasks**. Launched with a bounded wrapper in the current interactive `orch` turn, no legacy Rhizome tool use or hardware interaction.

Private real output: `/data/workspace/v851se-integration-20261121-reviewed/build/issue87-yocto/logs/issue231-shared-cache-dryrun-20261125.log` and adjacent `.rc` (exit code), `.wrapper`. Initial `PSI some/full avg10=0.00/0.00%`, `MemAvailable=4,475,556 KiB` (~4.27 GiB), `/data` 113 GiB free, `SwapFree=10,168 KiB` (not a veto). At ~77s, `PSI avg10/avg60 some/full=0.00`, `MemAvailable=3,779 MiB`, no memory pressure and no stop. The BitBake log began with `Loading cache...done. Loaded 0 entries from dependency cache. Parsing recipes...`. Results and qualification follow below.

## Actual bounded dry-run result — PASS

The actual dry-run exited `0` **within the 110-second bound**, with no recipe compilation. The full log is 4,754 B, SHA256 `156c24f555ee4e7c1bbcd2f0308f1d25ce5126919a99481cc16cf308ac911c78`:

```
Parsing of 1772 .bb files complete (0 cached, 1772 parsed). 3011 targets, 555 skipped, 1415 masked, 0 errors.
Sstate summary: Wanted 13 Local 13 Mirrors 0 Missed 0 Current 32 (100% match, 100% complete)
NOTE: Tasks Summary: Attempted 150 tasks of which 150 didn't need to be rerun and all succeeded.
```

`TUNE_FEATURES` is `arm vfp cortexa7 neon thumb callconvention-hard` for this build. The selected `catplay-g-iphone -c package` graph had **13 matching local sstate artifacts and zero sstate misses**; 150 tasks were already satisfied. This is evidence that the current integration build can reuse its matching sstate and existing per-build stamps, **not** a clean rebuild comparison or proof that other recipes have identical signatures. There were ten pre-existing metadata warnings (offset helper/skipped vars, C2A config unusual values, `meta-python` no matched bb files), but **zero parse errors**.

Throughout the monitored run `PSI some/full avg10=0.00/0.00`, no memory pressure. `MemAvailable` transiently fell from 4,475,556 KiB to ~3,779 MiB then recovered to 4,468,876 KiB. Low swap was never used as a stop condition. Disk remained 113 GiB free. This is a successful bounded test that would have been incorrectly vetoed by the old unconditional free-swap threshold.

**No cache hit-rate claim from mere cache directory sizes, number of scheduled BitBake tasks, or a timed-out parse.** A real setscene vs run-task comparison requires completing recipe parse/dry-run without recompiling and recording runqueue details. Do not claim cache regression simply because BitBake reports zero *dependency-parse* cache entries: that is a different cache from sstate.
