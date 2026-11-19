# Exact stock `adbd` ARM analysis — autonomous UDC binding confirmed

**Date:** 2026-11-20 AEDT. **Source:** privately retained verified stock V851SE Yunlian firmware `202507291728CA`, Linux `4.9.191`. **Scope:** static host disassembly and passive host USB/Windows network observations only. No new TCP ADB, CGI, target command, configfs write, USB switch, power-cycle, firmware modification or NAND/FEL operation.

## Provenance

- Exact rootfs SquashFS from private Windows backups: **12,976,128 bytes**, SHA-256 `fd551910bee12595ac5fd9d85f7cc38c200fdafb4b970e807af1fb592a4733bd`, matched stored stock inventory before `unsquashfs` selective extraction.
- Private `/bin/adbd`: **104,060 bytes**, SHA-256 `69a2966a55834ff97aa4e88e159cbe6bcc736f6a0883b0a27f2a05efd5154512`, stripped ELF32 little-endian ARM EABI5, dynamically linked with musl, entrypoint `0x11dd4`.
- Private `/etc/init.d/adbd`: **1,979 bytes**. Exact script reviewed locally, not copied into Git; its parent configfs guard erroneously bypasses `g1` creation if `/sys/kernel/config/usb_gadget` is already present. Script creates an FFS gadget, but itself **does not** write `g1/UDC`.
- For reproducibility, extracted only these two private files in user-owned WSL cache; obtained ARM disassembler radare2 6.0.7 and GNU ARM binutils 2.46 as unpacked user-local Ubuntu package files (no host package installation). No Ghidra headless available; no requirement to install it to establish the code path below. All virtual addresses below are **ELF VAs** from this exact binary, not guest addresses from running process or offsets into raw stock firmware.

## Exact control-flow evidence

| ARM virtual address | Disassembled instruction/function | Meaning, limited to code evidence |
| --- | --- | --- |
| `0x13b88–0x13b9c` | `access("/dev/android_adb", F_OK)`, conditional branch | Tests Android USB endpoint availability in `adbd` main startup |
| `0x13ce0–0x13cf4` | `access("/dev/usb-ffs/adb/ep0", F_OK)`, conditional branch | If Android endpoint is absent, checks FunctionFS endpoint and skips USB init when absent |
| `0x13ba0–0x13ba4` | conditionally calls function at `0x228bc` | USB/FunctionFS initialization is **startup-gated** by endpoint presence |
| `0x228bc–0x228d8` | second `access("/dev/usb-ffs/adb/ep0", F_OK)` and branch | Dedicated USB init path distinguishes FFS endpoint availability |
| `0x229b8–0x22a6c` | prints FunctionFS-use diagnostic; initialises thread state; `pthread_create` | Starts a separate USB worker thread in the FFS-present path |
| `0x2213c–0x22168` | `opendir("/sys/class/udc")`, `readdir` | USB worker enumerates UDC names; actual choice determined by runtime directory contents |
| `0x221e8–0x221fc` | `open("/sys/kernel/config/usb_gadget/g1/UDC", O_RDWR)` and error branch | **Proof that stock daemon attempts to open the gadget bind attribute for writing** |
| `0x22210–0x22230` | `strlen` on selected UDC string; `write(fd, name, length)`; `close(fd)` | **Proof of an executable autonomous UDC-binding write path in `adbd`**, without stock init script writing it |

This is stronger than binary string presence: exact ARM call/instruction flow has been inspected. We have **not** executed the FFS-enabled branch on the actual dongle, so there is no claim it successfully binds when the vendor `sunxi` gadget already holds the sole UDC. It may fail with busy/other error. The dynamic sequencing among the USB thread, TCP listener, kernel configfs and stock UDC remains untested; ELF disassembly alone does not prove concurrent *working* USB and TCP ADB.

## Impact on the conditional, user-approved experiment

**Gate A is not currently demonstrably safe enough to run:** prepopulating `g1` and mounting FunctionFS can enable a code path that itself tries to write `g1/UDC` when `adbd` starts or restarts. It would be wrong to promise that an *unbound* configfs setup is guaranteed not to perturb stock USB; the exact source establishes the opposite possibility. The current stock temporary-TCP startup happened **before** ep0 existed and the code skipped USB init; adding ep0 afterward does not retroactively establish the readiness of the already running daemon. We cannot assume an unsolicited daemon restart won't occur. Thus a prepared `g1` with existing TCP adbd does **not** meet the stipulated Gate B requirement of a *verified, same existing daemon* holding ready FunctionFS and preserving TCP.

**Gate B is NO-GO under the current approved plan.** Do not invoke stock `S80adbd`, restart the daemon, start a second daemon, release `sunxi/UDC`, bind `g1/UDC`, or try USB `adb usb`. The coordinator outbox `c73655f` explicitly requires **new user permission for a different daemon lifecycle and risk/plan**, even though the user granted advance permission for the limited prior experiment. Before any future dynamic attempt, design a bounded locally executed Windows-side sequence with independent timeout/rollback (not WSL tunnel-dependent), exact stock UDC/FFS ownership guards and physical power-cycle access; be clear that manual power-cycle is not guaranteed recovery.

## Host preservation evidence after static work

Laptop network still on the original `Kronos` Wi-Fi. Re-read WSL-visible sysfs USB descriptors and compared the **actual 385 bytes**, not the fake sysfs stat size, to the cached pre-experiment stock baseline: **byte-for-byte identical**, SHA-256 `fa93fc7eae44a864341b60927565204844a9489fab1d59e205cf29b1ed1319db`. This is a host enumeration comparison, not a functional iPhone/CarPlay test.

**Remaining decision:** Is it worth seeking a new, explicitly scoped approval for temporary **daemon restart with g1/FFS already mounted**, accepting the now-proven autonomous UDC claim attempt? The less invasive alternative is to stop at source-backed NO-GO and focus on the firmware port, where USB access exists without disturbing this working stock dongle.
