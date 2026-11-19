# Exact stock `adbd` static-analysis handoff — laptop reconnection

**Scope:** User approved **offline static reverse engineering** on 2026-11-19. This does **not** authorise live CGI, a new Wi-Fi cycle, adbd startup/restart, `strace` on target, g1/FFS creation or any USB configfs writes. Gate A/B remain closed pending further explicit approval and coordinator review.

## Evidence baseline

- Target stock Yunlian firmware: `202507291728CA`, kernel `4.9.191` (not CatPlay 7.2).
- Exact private rootfs SquashFS: **12,976,128 bytes** and SHA-256 `fd551910bee12595ac5fd9d85f7cc38c200fdafb4b970e807af1fb592a4733bd`.
- Live Stage 1 capture: only `sunxi` bound to sole `4100000.udc-controller` and no configured `g1` or FunctionFS mount after a *temporary TCP ADB* startup. This could reflect defective init script creation guards, daemon startup sequencing, disabled USB code paths, or binding failure; **do not choose one explanation without code evidence**.
- Already established from offline rootfs source: `/etc/init.d/adbd` has suspicious parent configfs guard and sets up `g1`/FunctionFS; exact ARM32 `/bin/adbd` contains `/sys/kernel/config/usb_gadget/g1/UDC`, `/dev/usb-ffs/adb/ep0`, and TCP configuration markers. These are presence clues, **not proof of actual write/bind behaviour**.

## When laptop returns: analysis only, without switching Wi-Fi

1. Check the existing Laptop-WSL MCP connection. Locate the previously saved private `v851se-stock-rootfs.squashfs`, **without** copying it into the repository or over the tunnel/Git mailbox. If unavailable, do not substitute an unverified build or a public emulator binary. Check `unsquashfs` and Ghidra/`analyzeHeadless` availability.
2. Run the safe extraction from this worker branch (after obtaining the branch locally or copying the script contents), using a **new directory outside Git**:

   ```bash
   umask 077
   python3 tools/carlinkit-diag/stock_adbd_static_preflight.py \
     --rootfs "$PRIVATE_STOCK_DIR/v851se-stock-rootfs.squashfs" \
     --out-dir "$HOME/.cache/v851se-adbd-private"
   ```

   This verifies **the exact** rootfs SHA and size *before* extracting only `bin/adbd` and `etc/init.d/adbd`; verifies ELF32 little-endian ARM, prints only allowlisted marker booleans, private binary digest/size and permission scope. Output private files are 0600 inside a 0700 directory. It never executes `adbd`, changes the device, or publishes raw strings. `unsquashfs` is required; missing utilities give a clean no-go.
3. Privately inspect the **complete** init shell script without running it: entrypoints and creation guard; `g1` attributes, configs, FFS symlinks, mount flags and ordering; environment and daemon launch; exact teardown. Keep script text private. Record only non-sensitive conclusions with file offsets/line numbers and proof of branch condition.
4. Load the verified extracted `bin/adbd` in Ghidra offline (ARM, ELF32, little endian). Optional automated xref helper: `tools/carlinkit-diag/ghidra/v851se_adbd_xrefs.py` (reports only allowlisted references/function addresses; not an automatic verdict). Example if Ghidra headless is installed:

   ```bash
   mkdir -p "$HOME/.cache/v851se-ghidra-projects"
   chmod 0700 "$HOME/.cache/v851se-ghidra-projects"
   "$GHIDRA_HOME/support/analyzeHeadless" "$HOME/.cache/v851se-ghidra-projects" V851SEAdbd \
     -import "$HOME/.cache/v851se-adbd-private/bin/adbd" \
     -scriptPath "tools/carlinkit-diag/ghidra" \
     -postScript v851se_adbd_xrefs.py
   ```

   Use a **private Ghidra project** directory. Do not commit its project files or decompiled code. The reference helper uses Ghidra's documented `Memory.findBytes(Address, byte[], byte[], boolean, TaskMonitor)` API and `-postScript` invocation (see https://ghidra.re/ghidra_docs/api/ghidra/program/model/mem/Memory.html and https://ghidradocs.com/11.4_PUBLIC/support/analyzeHeadlessREADME.html). Its Jython syntax is checked, but the real import/postScript execution has **not** been validated yet. This Jython script is prepared but cannot be end-to-end tested until Ghidra and the exact binary are available.
5. For each `g1/UDC` xref, follow the exact callers to `open/openat`, `write`, `fopen/fprintf`, `syscall`, or other file operations; prove **access mode and written content** rather than assuming from the literal. Identify guards for existing UDC owners, error-handling paths and whether writes originate in the init script instead. Follow FunctionFS descriptor/`ep0` opening and `ready` logic relative to TCP listener and daemon main startup. Consider compiler-inlined paths, indirect calls, statically linked libraries and missing xrefs. Where evidence is only circumstantial, say so.
6. Answer distinctly: (A) what the stock init script demonstrably does, (B) what `adbd` demonstrably attempts on USB when FFS/g1 exists, (C) whether the same process can serve TCP/USB concurrently, (D) what its behaviour is when `sunxi` already owns the UDC, (E) whether an unbound g1/FFS-only Gate A could cause autonomous binding, and (F) exact remaining unknowns needing **separately authorised** dynamic tracing. If disassembly cannot establish a behaviour, do not report it as proven.

## Safety and reproducibility

Only static host file reads, private extraction and optional local Ghidra analysis. No `adb`, `strace` on device, USB changes, CGI, firmware flashing or target executable invocation. Do not print full binary or private rootfs contents in chat/tool reports. Keep public Git commits to allowlisted audit summaries, scripts, tests, and coordinator messages. Stop on hash mismatch and report the mismatch categorically **without disclosing bytes**. Any future Gate A must fail closed on UDC ownership/FFS readiness and require explicit approval; Gate B requires a further approval after Gate A evidence.
