# jLap USB power research (#905)

## Scope and known baseline

The Dell Latitude E7250 (board 0V8RX3 A01, BIOS A24) has Intel Wildcat
Point-LP xHCI 8086:9cb1. Prior tests in #835 found that root-port disable
and controller D3hot re-enumerate the dongle without resetting its uptime.
The root hub advertises no power switching. Native RTC S3 did reset the
dongle and remains the established fallback. Keep systemd sleep policy
unchanged and coordinate whole-host suspend. This research is independent
of the encoder work.

A candidate board schematic suggests EC-controlled USB power switches,
but exact board and physical socket mappings are unverified. Dell's
published USB PowerShare documentation describes charging policy, not
an established per-port VBUS runtime API. Do not equate USB logical
disconnect with removal of VBUS.

- Dell PowerShare: https://www.dell.com/support/kbdoc/en-am/000156341/usb-powershare-feature-on-dell-laptops
- Dell E7250 system overview: https://www.dell.com/support/manuals/en-id/latitude-e7250-ultrabook/late7250om/system-overview?guid=guid-b6ffcab1-b71d-4d58-8261-96d7369aea2a&lang=en-us
- USB hub power switching: https://github.com/mvp/uhubctl

## Offline analysis setup, 2026-12-10

On jLap, user-local REA 7.0.0, Ghidra 12.2, ARCompact extension
ghidra-rare-v1.0.0, Temurin JDK 25.0.5.1 and Node 22.23.5 are installed
under ~/.local/opt/rea-7.0.0. REA launcher: ~/.local/bin/rea.
Ghidra provider doctor and a synthetic x86 raw-binary inspection passed.
REA's raw import architecture enum does not include ARC; direct Ghidra
is used instead. No MCP registration is required.

- Ghidra: https://github.com/NationalSecurityAgency/ghidra/releases/tag/Ghidra_12.2_build
- ARCompact: https://github.com/aleph-void/ghidra-arcompact
- REA: https://github.com/morluto/rea

The existing private EC artifact is a 262144-byte extraction from
Dell's A24 update (see #905). Its SHA-256 is
`1004c401223b4b4ad27367e2522bb9252aa8a9df44715b522335feb226adfb61`.
Do not commit the vendor image or copy it to DawnHA.

## Reproducing the headless analysis

Run on jLap, with the existing private extraction and an unused project
name. Ghidra rejects project paths containing hidden path components.

```sh
root="$HOME/.local/opt/rea-7.0.0"
export JAVA_HOME="$root/jdk"
export PATH="$JAVA_HOME/bin:$PATH"
headless="$root/ghidra_12.2_PUBLIC/support/analyzeHeadless"
image="$HOME/cedrus-835-compile/dell-a24-research/entries/01-3e3df348-70a6-4a5a-8b8f-a2d2f66dd02c.bin"
project="$HOME/rea-smoke/905"
mkdir -p "$project"
sha256sum "$image"
"$headless" "$project" ec-a24 -import "$image" -loader BinaryLoader \
  -processor ARCompact:LE:32:default -cspec default -noanalysis -max-cpu 2
"$headless" "$project" ec-a24 -process "$(basename "$image")" \
  -analysisTimeoutPerFile 90 -max-cpu 2
# Set repo to the checked-out repository location on this host.
"$headless" "$project" ec-a24 -process "$(basename "$image")" \
  -noanalysis -readOnly -scriptPath "$repo/tools/ghidra-offline" \
  -postScript ProgramSummary.java
```

For the initial analysis the import and save succeeded, and the automatic
analysis reported 19 seconds (analyzer total). The read-only summary
reported language ARCompact:LE:32:default, image base ram:00000000,
944 candidate functions, 35177 instructions, 1449 defined data items,
and 278528 bytes of modeled memory. The modeled memory exceeds the
file size by 16384 bytes; this is not additional extracted firmware.
The exact extra memory mapping has not yet been established.

Counts are analyzer output, not proof of instruction or function
correctness or of a physical EC flash mapping. A successful import
does not establish that the target's actual entry point or memory
layout matches the selected model.

## Open questions

- Confirm physical board and port-to-switch mapping.
- Establish which documented, reversible controls (if any) affect VBUS
  while the host is running.
- Validate EC architecture and image mapping independently.
- Keep the RTC S3 fallback; a verified switched external USB hub is
  another potential solution if native independent VBUS control is not
  available. Neither a new hub nor any EC or BIOS changes were tested.

No firmware execution, flash, live EC/SMI/MMIO writes, BIOS changes, or
device trials are authorized by this offline research.
