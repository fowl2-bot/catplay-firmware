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
set -eu
root="$HOME/.local/opt/rea-7.0.0"
export JAVA_HOME="$root/jdk"
export PATH="$JAVA_HOME/bin:$PATH"
headless="$root/ghidra_12.2_PUBLIC/support/analyzeHeadless"
image="$HOME/cedrus-835-compile/dell-a24-research/entries/01-3e3df348-70a6-4a5a-8b8f-a2d2f66dd02c.bin"
expected_sha256=1004c401223b4b4ad27367e2522bb9252aa8a9df44715b522335feb226adfb61
project="$HOME/rea-smoke/905"
# Set repo to the checked-out repository location on this host.
repo="${repo:?set repo to the checkout path}"
mkdir -p "$project"
test "$(wc -c < "$image")" -eq 262144
printf '%s  %s\n' "$expected_sha256" "$image" | sha256sum -c -
"$headless" "$project" ec-a24 -import "$image" -loader BinaryLoader \
  -processor ARCompact:LE:32:default -cspec default -noanalysis -max-cpu 2
"$headless" "$project" ec-a24 -process "$(basename "$image")" \
  -analysisTimeoutPerFile 90 -max-cpu 2
"$headless" "$project" ec-a24 -process "$(basename "$image")" \
  -noanalysis -readOnly -scriptPath "$repo/tools/ghidra-offline" \
  -postScript ProgramSummary.java
```

`sha256sum -c` exits non-zero on a digest mismatch, and `set -eu` then stops
the run before any Ghidra step. `RamModelSummary.java` and
`TimerSeedSummary.java` refuse to run unless the JVM command line contains
`-readOnly`. The check has not been run against Ghidra 12.2 here, because
neither Ghidra nor a JDK is installed in this environment. Before relying on
it on jLap, run each script once with `-readOnly` (must proceed) and once
without (must refuse).

For the initial analysis the import and save succeeded, and the automatic
analysis reported 19 seconds (analyzer total). The read-only summary
reported language ARCompact:LE:32:default, image base ram:00000000,
944 candidate functions, 35177 instructions, 1449 defined data items,
and 278528 bytes of modeled memory. The modeled memory exceeds the
file size by 16384 bytes; this is not additional extracted firmware.
A read-only block inventory identifies the extra 16384 bytes as the
uninitialized, non-executable AUX_REGS address space. The initialized
ram block spans 00000000..0003ffff (262144 bytes).

Counts are analyzer output, not proof of instruction or function
correctness or of a physical EC flash mapping. A successful import
does not establish that the target's actual entry point or memory
layout matches the selected model.

## Analysis assumption: gp = 0x800164

`RamModelSummary.java` sets the ARCompact global pointer (`gp`) to
`0x800164` for the initialized image range. The value lies inside the
candidate 16 KiB DCCM block at `0x800000`. Status: **assumption, not
reproduced**.

- The commit that introduced it (`de90036`) says GNU ARC disassembly of the
  reset entry initializes `gp`. That commit does not record the instruction,
  its file offset, its encoding, or the decoded value.
- The jLap log it cites (`~/rea-smoke/905/ram-model.log`) is not in this
  repository.
- Therefore `0x800164` is not derived from committed artifacts, and this
  document does not claim a derivation. Model results that depend on `gp`
  (for example, removal of the `unaff_gp` placeholder) are conditional on it.
- To turn this into a derived value, cite the reset-entry instruction that
  loads `gp` from the verified image, with its offset, encoding and decoded
  immediate, and record the decoding step so it can be rerun. Until then, do
  not cite `gp` as evidence.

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

## Follow-up: 2026-12-10

The read-only MemorySummary.java and StringReferenceSummary.java scripts
can be substituted for ProgramSummary.java in the reproduction command.
Both ran successfully against the saved project. String inventory found
87 defined string objects, 70 with Ghidra references. One matched
USB_SHARE and was referenced. This does not establish a runtime control
path. Logs remain under ~/rea-smoke/905/ on jLap.

Dell Command Configure 3.2.1 describes external USB control as an
aggregate enable/disable setting, not a targeted physical power switch.
Dell PowerShell Provider distinguishes USB functionality from devices
that remain available. PowerShare documents charging policy. None of
these sources establishes an in-session per-port VBUS toggle on E7250.

- https://www.dell.com/support/manuals/en-us/command-configure-v3.2.1/dellcommandconfigure_cli_3.2.1/-usbportsexternal?guid=guid-f4e37dae-6cde-4b72-a5d0-3c8f5a34c5c8&lang=en-us
- https://www.dell.com/support/manuals/en-us/command-powershell-provider/dcpp_2_9_1_rg/usbconfiguration?guid=guid-d4a58936-701f-40e8-acfc-4e3080b18844&lang=en-us
- https://docs.kernel.org/driver-api/usb/power-management.html

Read-only host inventory: Linux 7.0.0-44-generic; no firmware-attributes
entries found; Dell laptop/WMI/SMBIOS/hwmon modules loaded; none of
smbios-token-ctl, cctk or uhubctl on PATH. The xHCI USB2 tree has the
dongle at port 4 and separate mass storage at port 2. No device state
changed. Linux documents that logical port state does not establish
whether VBUS is actually supplied. The lack of a documented control
is not proof that the hardware cannot switch it.

## Board identity and independent power switches

The V8RX3 Dell part is described by an authorized parts supplier as the
E7250 i5-5300U base assembly, not a bare motherboard identifier.
A resale listing associates V8RX3 with G9CNK, and multiple system-board
suppliers associate G9CNK with ZBZ00 / LA-A971P. This is corroboration
rather than a physical PCB identification. Other E7250 variants use
LA-A972P; do not assume identical wiring across variants or revisions.

Sources:
- https://store.emprgroup.com.au/p-534581-dell-v8rx3-assembly-base-assembly-or-group-i5-5300u-single-channel-e7250.aspx
- https://www.ebay.com/itm/115713912461
- https://central-parts.com/products/as-is-dell-oem-latitude-e7250-motherboard-w-intel-i5-5300u-sr23x-ivc03-g9cnk
- https://www.waresphere.com/store/g9cnk-dell-latitude-e7250-motherboard-w-i5-5300u-la-a971p.html

Candidate LA-A971P schematic, dated March 19 2014, shows separate
USB power-switch circuits on sheets 31–32 and EC-related signals
on sheet 35. The TPS2544 PowerShare controller is distinct from the
ordinary USB switches. TI's February 2013 datasheet confirms that
the TPS2544 supports actual output discharge, not merely data
disconnect. Component population and physical routing on jLap
have not been inspected. The candidate schematic also contains dock
multiplexing and alternate component markings; the physical board
revision and connector routing remain open questions.

- https://manualmachine.com/compal/laa971pgoliadmlk12uma/3831875-schematic/
- https://www.ti.com/product/TPS2544
- https://www.dell.com/support/kbdoc/en-bg/000125548/latitude-7250-e7250-visual-guide-to-your-computer

Read-only sysfs inventory on jLap confirms ACPI RHUB.HS01, HS02 and
HS04 as hotplug ports with USB3 companions 1, 2 and 4 respectively.
The dongle remains on HS04; USB mass storage is on HS02. The
port-location values match the corresponding companion numbers.
Other port descriptors include unused/internal/dock possibilities;
they do not uniquely identify external socket positions. No USB
devices were disconnected during this inventory.

Conclusion: separate hardware VBUS switching is plausible and
supported by the candidate board documentation. Neither the
Linux root-hub descriptor nor the documented BIOS setup policy
establishes an OS-accessible in-session switching API. The exact
socket mapping and a supported runtime control remain unverified.

## EC timer-table follow-up (2026-12-10)

The original EC image digest was rechecked and is unchanged. Read-only
Ghidra analysis shows that TMR_USB_SHARE_S5_INIT is referenced as data,
not directly by an instruction. Independent byte-level parsing confirms
a contiguous table of 35 little-endian string pointers starting at file
offset 0x244c4, with INVALID_TIMER_ID and NUM_TIMERS as bookends and
33 TMR_ names. The USB sharing label is entry 2. ACPI S5 is soft-off,
not S0 working state; the name suggests shutdown charging initialization,
but a name alone cannot prove the function's actual execution context.

Reproduction (on the existing private image, no device access):

```python
import struct
from pathlib import Path
import sys

image = Path(sys.argv[1]).read_bytes()
for i in range(35):
    ptr = struct.unpack_from("<I", image, 0x244c4 + 4*i)[0]
    assert ptr < len(image)
    name = image[ptr:ptr+100].split(b"\0", 1)[0]
    assert name and all(32 <= c < 127 for c in name)
    print(i, name.decode("ascii"))
```

Ghidra's inferred reference from a nearby function is to the preceding
data, not the USB label. The reference was therefore a false lead for
this purpose. A scan for the name-table base in both ordinary little
endian and ARC halfword-swapped encodings finds two candidate instruction
operands; GNU ARC objdump confirms both as genuine base loads. Both
consumers address four records following the name-pointer table, rather
than the USB label pointer. This supports timer-related code nearby but
does not establish a link to a USB charging timer callback. Ghidra had
not assigned either consumer to a function, and missed one instruction
entirely; the raw-binary automatic-analysis counts are incomplete.

Raw logs: ~/rea-smoke/905/share-refs.log, share-table.log,
timer-function.log, timer-consumers.log on jLap. GNU ARC tools already
exist in ~/cedrus-835-compile/dell-a24-research/arc-tools/.
ACPI reference:
https://uefi.org/htmlspecs/ACPI_Spec_6_4_html/16_Waking_and_Sleeping/sleeping-states.html

No supported S0 per-port VBUS operation or verified USB timer handler
has been identified. No hardware operations were performed. Continue
with offline separation of timer diagnostics from actual scheduling,
and mapping against documented Dell interfaces; retain S3 fallback.

## Runtime interface and timer metadata audit

Read-only Ghidra inventory of all 35 name-table slots confirms no
recognized references to the pointer slots, and 35 references to the
strings, all from data rather than instructions. This describes the
current analysis database, not all possible computed references.
The USB string alone is not evidence of a callable timer handler.
Raw log: ~/rea-smoke/905/timer-name-summary.log.

The upstream Wilco EC USB charging policy, documented for Linux 5.5
(October 2019), supplies power unconditionally in S0; its policy
affects low-power states. This is relevant Dell prior art but not
proof of shared firmware with the E7250. jLap has no GOOG000C ACPI
or platform device, no Wilco usb_charge attribute, and no loaded
Wilco module. No GPIO character devices are exposed either.

- https://git.zx2c4.com/wireguard-linux/commit/Documentation/ABI?id=fdf0fe2df3e32103dc87d4cd4d3be3653c0fd30d
- https://docs.kernel.org/6.13/admin-guide/abi-testing.html
- https://www.dell.com/support/kbdoc/en-us/000156341/usb-powershare-feature-on-dell-laptops?lang=en

The saved DSDT and 13 SSDT disassemblies show the target HS04
namespace declares _ADR, _UPC and _PLD, with no per-port power
method. XHC has controller-wide _PS0/_PS3 and RHUB has _PS0/_PS2/_PS3
wrappers which conditionally call optional platform hooks; no hook
definitions were found in the saved disassembly set. This is a
static namespace finding, not proof that the running AML namespace
contains no dynamically loaded definitions. The controller remains
active, with d3cold_allowed=1; no settings were changed.

Linux exposes the ACPI physical_location directory for the ports.
HS01 and HS02 report panel=back, horizontal_position=left;
HS04 reports panel=unknown, horizontal_position=left. All three
report dock=no and lid=no. The ambiguous descriptions do not
establish which physical socket is the dedicated PowerShare port.

Conclusion: the inspected standard OS interfaces provide no supported
targeted VBUS toggle. Revisit only if a documented model-specific
interface or stronger physical mapping emerges; do not infer a
usable control from generic timer metadata or optional ACPI hooks.

## Live SMBIOS token and xHCI capability cross-check

The global libsmbios CSV has numbered USB port policy tokens for ports
00 through 29 (60 enable/disable entries). This is a cross-model
catalog, not a list of features supported by the E7250. Dell's attribute
rename reference maps old USBPort04 to UsbPortsRear5 on applicable
systems, so its numeric suffix is not necessarily the xHCI port number.

Read-only enumeration of jLap's seven SMBIOS type 218 structures
(/sys/firmware/dmi/entries/218-*/raw) returned 39, 39, 39, 39, 39, 37
and 10 non-sentinel token IDs, respectively: 242 distinct IDs. The
format is an 11-byte header followed by six-byte token records, as
documented by the Linux dell-smbios parser. None of the 60 catalog
numbered-port tokens occurs in these structures. The ten USB-related
entries are the enable/disable pairs for USB boot emulation, USB wake,
external USB ports (aggregate), USB PowerShare, and USB 3.0. This
independently confirms the original #905 handoff. It does not measure
the current settings or establish the physical effect of a setting.
No SMI calls or firmware-setting changes were made.

Both xHCI root-hub descriptors, USB2 and USB3, were re-read and report
wHubCharacteristics=0x000a (no power switching, per-port overcurrent
protection). Linux xhci_common_hub_descriptor derives the switching
mode from HCC_PPC. Thus the root-hub declaration is not merely a missing
userspace utility or a uhubctl compatibility issue. The USB core's
runtime port power-off interface depends on the advertised switching
capability. This remains consistent with the earlier negative runtime
test. No port power or reset operation was performed in this audit.

References:
- https://github.com/dell/libsmbios/blob/master/doc/token_list.csv
- https://www.dell.com/support/kbdoc/en-us/000146727/reference-list-for-updated-names-of-attributes-and-possible-values
- https://github.com/torvalds/linux/blob/master/drivers/platform/x86/dell/dell-smbios-base.c
- https://github.com/torvalds/linux/blob/master/drivers/usb/host/xhci-hub.c
- https://docs.kernel.org/driver-api/usb/power-management.html

The supported BIOS and USB interfaces are now independently checked
against this particular host rather than inferred from generic Dell
documentation. A hidden implementation cannot be ruled out, but no
supported per-port S0 power control is established.

## Actual A24 setup metadata extraction

On jLap, BIOSUtilities 25.6.9 was installed into a private Python
virtual environment under ~/rea-smoke/905/bios-inventory/venv.
Its standard DellPfsExtract parser successfully unpacked the original
vendor update without modifying or executing the update image.
The output includes a 6 MiB system BIOS and the EC component identified
as A.8. The independently extracted EC SHA-256 matches the original
256 KiB artifact. The system BIOS SHA-256 is
94b659e4bbe3cc0a89bfdfb09cb78a3d5df88f2eee73be1120b3895991dd0669.

Ubuntu uefitool-cli 0.28.0+A73-1 was downloaded and checksum-verified
against the package index, then unpacked locally (no system package
installation). Its UEFIExtract NE A73 parser produced 2196 leaf
body.bin files, occupying approximately 57 MiB. All artifacts and logs
remain on jLap under ~/rea-smoke/905/bios-inventory.

Case-insensitive ASCII and UTF-16LE scans of all leaf bodies locate
USB Configuration, Enable External USB Port, Enable USB3.0 Controller
and USB PowerShare exclusively in the SetupPrep PE32 section. Its
English help strings describe PowerShare as off-state charging and
its configurable battery cutoff. USB Port 04 and Selective USB were
not found. The string inventory does not establish that all UI options
are available on this configuration, nor rule out unlabelled firmware
functionality.

This independently confirms the actual BIOS UI metadata is consistent
with the E7250 manual and advertised SMBIOS tokens. No model-specific
in-session per-port power control was discovered.

References:
- https://github.com/platomav/BIOSUtilities
- https://github.com/LongSoft/UEFITool
- https://www.dell.com/support/product-details/en-au/product/latitude-e7250-ultrabook/resources/manuals

No firmware execution, flashing, setting changes, or hardware tests
were performed.

## EC timer scheduler recovery

Returned to the EC A.8 image after decoding the BIOS setup metadata.
GNU ARC disassembly establishes two function entry candidates at
0x5084 and 0xb970, previously not assigned to functions by Ghidra.
Explicitly disassembling and creating those functions in a temporary
read-only analysis session increases the function count from 944 to
946. Both decompile successfully (160 and 88 modeled bytes). Ghidra
reports that the temporary database changes are discarded afterward.

The first function checks expiry of four periodic records and
processes pending timer entries. The decompiler shows a conditional
indirect callback or event-flag operation; it does not fully recover
the live pointer state. The second initializes the periodic records
and invokes other initialization routines. It has an inferred data
reference from an apparent function-pointer table. Direct raw-image
parsing confirms the four interval fields contain 125, 250, 1000 and
60000, with destinations outside the file mapping. Units, exact
RAM mapping, callback identities and USB relevance remain unverified.

The 35-entry diagnostic timer-name table is separate from these
four periodic records; do not equate the USB sharing name index
with one of the periodic records. The actual USB timer callback
has not been identified. This is a concrete scheduling-code lead
rather than additional evidence about the BIOS UI.

Reproduce against the unchanged A.8 artifact by substituting
TimerSeedSummary.java for ProgramSummary.java in the earlier
headless command, retaining -noanalysis and -readOnly. The script
was tested twice using the saved Ghidra project. Logs on jLap:
~/rea-smoke/905/timer-seeded.log and timer-seed-summary.log.
The image digest remains unchanged. No firmware or device execution,
no live register access, and no hardware state changes occurred.

## EC RAM and compiler model experiment

GNU ARC disassembly of the reset entry confirms initialization of
the stack and global pointer; both lie in the candidate DCCM region.
The public MEC1609 and MEC1632 documentation describes 16 KiB DCCM
at 0x800000. This is corroborating evidence from related chips,
not an authoritative MEC5085 datasheet. No exact MEC5085 RAM map
was located.

In a temporary Ghidra session, added an uninitialized 16 KiB
non-executable candidate DCCM block and applied the startup global
pointer value to the analysis context. The latter is a working
assumption for ordinary application code, not proof that the
register remains constant everywhere. Both seeded timer routines
again decompiled. The scheduler no longer contains the unaff_gp
placeholder, although extraout_r2 and the indirect callback remain
unresolved. The initializer has neither placeholder. The experiment
does not populate live RAM or reveal actual callback contents.

The ARCompact extension's default compiler specification marks r2
as killed by calls. Independent GNU ARC disassembly of the small
timer-comparison helper shows it is a leaf routine that does not
modify r2. This explains one possible source of unnecessary
unknowns in scheduler decompilation. It does not justify treating
r2 as preserved globally. Prefer narrowly verified callee-specific
analysis over changing the processor-wide ABI.

Reproduce by substituting RamModelSummary.java in the earlier
Ghidra command, with -noanalysis -readOnly. It completed on jLap;
the temporary program changes were discarded. Output log:
~/rea-smoke/905/ram-model.log. No peripheral models or live
controller access used. USB-specific timer handler remains unknown.

Related chip documentation:
- https://www.alldatasheet.jp/html-pdf/1451560/MICROCHIP/MEC1632-AUE/32882/57/MEC1632-AUE.html
- https://device.report/m/a33f8f01cb5088facb111829eeaf246b10d0d2553294a35ae2cc2aa53c0a815d

## EC timer queue structural recovery

A callee-specific Ghidra inline experiment on the verified small
timer comparator did not remove the extraout_r2 placeholder in
the scheduler. Both inline and non-inline versions decompiled,
but neither resolved the indirect callback. The generic ABI and
extension should not be globally modified on that evidence.
The temporary experiment was discarded; log on jLap:
~/rea-smoke/905/comparator-inline.log.

Independent GNU ARC disassembly is more informative here. The
timer insertion routine at 0x1934 rejects an insertion once the
queue count reaches 34, compares deadlines, shifts existing
records and copies four words into the insertion position.
The scheduler consumes records of the same 16-byte size.
The removal routine at 0x60e8 shifts subsequent records and
decrements the count. The lookup at 0x5ea4 compares the first
word of each record and returns an index or a not-found sentinel.
The remaining-time routine at 0x12bb0 distinguishes periodic
and queued timers. These relationships support the following
provisional record interpretation: ID, deadline, callback,
callback argument or event flag destination.

The structure is inferred from multiple independent consumers,
not from the timer-name strings. In particular, the 34-record
capacity is consistent with the initialization size of 544 bytes,
but does not establish a one-to-one correspondence with names.
A raw image scan found 13 halfword-aligned ARC immediate
encodings of the queue base and no aligned ordinary little-endian
encoding. Computed references may exist beyond those candidates.

The timer-specific callback has not yet been recovered. No
host-accessible control is established by the queue structure.
No EC operations or device state changes were performed.

## USB sharing timer registration candidate

GNU ARC linear disassembly of the unchanged EC A.8 image identified
one direct call candidate to the queue insertion routine. Its caller
builds a four-word timer record from an ID, callback, argument and
relative delay, replaces a prior timer with the same ID and inserts
the result. A second wrapper inserts only when the ID is absent.
There are 21 direct branch/call candidates to these two wrappers
in the linear disassembly; this is not a complete control-flow graph.

One registration site explicitly supplies ID 2, matching the index
of TMR_USB_SHARE_S5_INIT in the timer-name table. It supplies a
non-null callback, a zero argument and a relative delay of 200
timer units (units unverified). The callback contains several
conditional paths and calls two shared subordinate routines also
called by the registration routine. This is stronger evidence of
a USB-sharing-related execution path than the name pointer alone.
The correspondence between the name index and runtime ID is still
an inference, although the explicit registration supports it.

The remaining question is whether the two shared routines act on
the physical USB switch signals, and whether their caller context
is limited to shutdown/charging state. No GPIO mapping or S0
host-command interface has been established. Do not invoke the
callback or attempt arbitrary controller operations on this basis.

Reproduction: the full GNU ARC disassembly is retained privately
at ~/rea-smoke/905/ec-arc-disasm.txt. The relevant registration
and callback were checked against bounded disassembly from their
candidate function entries. No firmware image changes, device
execution, or hardware changes occurred.

## S3 versus S5 power-path comparison

Prior RTC S3 recovery actually restarted the V851SE (uptime reset).
Read-only journal inspection on December 10 confirms repeated native
ACPI S3 entries/exits, and mem_sleep is still deep. Uptime reset is
strong operational evidence of a dongle reset, not a direct electrical
measurement of VBUS.

The saved DSDT declares different S3/S5 sleep types and a shared
_PTS preparation chain. RPTS has S3-specific USB controller wake
status handling, conditional on power and OS policy, and an S5-only
branch; the shared sleep event is distinct from both. RWAK has S3
controller restoration paths. These AML branches are system power
management, not an isolated VBUS command.

The candidate schematic (sheets 4, 31, 35–36) distinguishes always-on
and run supplies, separately switched USB charging and ordinary
USB power branches, and PCH-to-EC sleep-state signals. Sheet 31
includes always-on 5 V around the USB switch circuitry. This makes
an EC-controlled switch transition during S3 plausible rather than
assuming that losing the run supply necessarily explains the reset.
Actual PCB revision, physical connector mapping, and rail voltages
are not yet measured. Dell's general PowerShare guidance also
distinguishes S3 from S4/S5 and notes dependence on BIOS policy.

Sources:
- https://manualmachine.com/compal/laa971pgoliadmlk12uma/3831875-schematic/
- https://www.dell.com/support/kbdoc/en-ca/000156341/usb-powershare-feature-on-dell-laptops

Research priority: compare the existing S3 entry/exit path with the
candidate S5 USB charging path and identify a common switch-control
operation, if present. Do not equate controller wake-status changes
with electrical power removal. A future separately approved physical
measurement at the dongle connector, compared with a PowerShare
socket and a known ordinary socket, would distinguish the hypotheses.
No new suspend, shutdown, firmware command or live device test was
performed in this audit; preserve other workers' active USB tests.

## Candidate connector mapping and historical S3 comparison

The March 2014 LA-A971P schematic sheets 31–32 associate USBP0
with the PowerShare circuit, USBP1 / SuperSpeed 2 with the
ordinary side branch, and USBP3 / SuperSpeed 4 with the ordinary
right branch. Both ordinary branches have a +5V_ALW input and
independent EC-related enables. This agrees with the live
HS01/SSP1, HS02/SSP2 and HS04/SSP4 companion topology if the
PCH USB2 signal numbers are zero-based. Consequently HS04, the
dongle port, is a strong candidate for the ordinary right branch,
not the PowerShare branch. Board variants, dock mux routing,
and actual socket identity remain unverified. The schematic
itself flags port mapping for checking; do not treat this as
physical confirmation.

Sources:
- https://manualmachine.com/compal/laa971pgoliadmlk12uma/3831875-schematic/
- https://manuals.plus/m/ba8761573de708ba42a16a2d91af898f8aa934e649edceab47d43804b6fabb7d

Historical kernel journal (Dec 9, 2026, 23:02 local):
native S3 began at 23:02:05 and resumed at 23:02:47. USB2 ports
2 and 5 were reset in place on resume; port 4 enumerated a new
device at 23:02:54. These events reinforce the known dongle
recovery observation, but neither reset nor re-enumeration is
itself a VBUS measurement. No new sleep or device operations
were performed. The distinction makes ordinary USB switch
policy during S3 more relevant than the S5 PowerShare timer.

Next evidence needed: physical socket identity and, during a
separately coordinated approved test, voltage observation at the
target connector versus another ordinary connector and PowerShare.
The independent native S3 recovery remains available; no supported
in-session host control has been demonstrated.

## Split-controller architecture correction

The candidate LA-A971P schematic block diagram (sheet 2) explicitly
distinguishes ECE5048 (sheet 35) from MEC5085 (sheet 36), joined by
BC-Link. The ordinary USB switch enable nets terminate on sheet 35,
not the main MEC5085's native GPIO sheet. The PowerShare enable
also crosses between the controller sheets. Earlier shorthand
"EC GPIO" should therefore be understood as a split-controller
system, not necessarily a native MEC5085 output.

Microchip's ECE5048 product page identifies it as a companion
Super I/O controller with 101 GPIOs, LPC and BC-Link, with a
low-power standby mode. The architecture is consistent with the
EC making system sleep policy decisions and the companion
implementing peripheral I/O. It does not establish which access
path is used by the actual A.8 code, nor any host-callable control.
The schematic is still a candidate board variant, not physically
verified. No register writes or live hardware tests performed.

References:
- https://manualmachine.com/compal/laa971pgoliadmlk12uma/3831875-schematic/
- https://www.microchip.com/en-us/product/ece5048

Prioritize understanding the companion device role in S3 and
the supported interface boundary; avoid assuming a native EC
GPIO mapping based on the firmware timer names.

## ECE5048 documented interface boundary

Microchip product brief DS00001807A, August 2014, pp. 1 and 3,
confirms all 101 GPIOs are BC-bus addressable. Figure 1 places
GPIO/PWM/tachometer registers behind the BC-Link slave and
shows LPC serving the UART and docking port switch/configuration.
This is stronger than merely noting that both interfaces are
present: no direct LPC GPIO path is depicted. The brief does
not provide a detailed ECE5048 register map, and does not rule
out undocumented functionality.

Linux prior art for the related ECE1099 is not portable without
further evidence. Its historical driver documentation describes
host access via SMBus, although the ECE1099 also supports BC-Link.
The ECE5048 product brief does not advertise the same SMBus host
interface. Neither the ECE1099 register map nor another MEC
generation's BC-Link master map should be assumed compatible.

Read-only live jLap inventory: four PNP devices (keyboard, touchpad,
parallel-port declaration, TPM); none bound to a companion GPIO
driver. No gpiochip device nodes or registered GPIO devices.
The current kernel has generic SCH, ICH and SCH311x GPIO support
available as modules, which is not evidence of ECE5048 support.
No probing, driver loading or hardware changes performed.

References:
- https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/DataSheets/00001807A.pdf
- https://docs.kernel.org/5.4/driver-api/smsc_ece1099.html
- https://github.com/torvalds/linux/blob/master/drivers/gpio/Kconfig

Conclusion: native host-side Super I/O GPIO access is not
established. The likely path remains the EC's companion bus,
under firmware ownership. The public documentation currently
does not establish a safe model-specific runtime operation.

## Follow-up #945: rail retention and repeated S3 observations

The candidate LA-A971P schematic sheet 3 power-state table keeps
+5V_ALW on in S3 on AC, but turns off +5V_RUN. Sheets 31–32 place
both ordinary USB switches on the always-on supply. The same
sheet 3 connector table corroborates the candidate mapping:
JUSB1 rear left (USB2 index 0, PowerShare), JUSB3 right side
(index 1), JUSB2 rear right (index 3). This matches HS01, HS02,
HS04 assuming the standard one-based hub numbering, but the
actual board revision and physical socket have not been verified.
Source: https://manuals.plus/m/ba8761573de708ba42a16a2d91af898f8aa934e649edceab47d43804b6fabb7d.pdf

Read-only kernel journal audit on December 10, covering December
9–10 local time, found eight completed native S3 cycles.
Every cycle had a new USB2 port 4 device within 5–7 seconds of
resume, while ports 2 and 5 reset in place. Sleep intervals were
42–44 seconds. Explicit port 4 disconnect appeared within the
resume window for five cycles. The other three may have started
with an already absent device; journal silence is not evidence
of electrical continuity. Data (AEDT):

| Entry | Suspend duration (s) | Port 4 new after exit (s) |
|---|---:|---:|
| Dec 9 18:51:38 | 44 | 5 |
| Dec 9 23:02:05 | 42 | 7 |
| Dec 10 12:49:10 | 43 | 6 |
| Dec 10 14:17:51 | 42 | 7 |
| Dec 10 14:38:08 | 44 | 5 |
| Dec 10 18:50:39 | 44 | 6 |
| Dec 10 19:29:25 | 44 | 5 |
| Dec 10 19:52:42 | 44 | 5 |

Reproduction: journalctl -k --since '2026-12-09 00:00:00'
--no-pager -o short-iso (as one command), group by PM suspend
entry, require ACPI S3 wake and PM suspend exit, count the first
USB 2-4 new-device event within 30 seconds and in-window reset
events for USB 2-2 and 2-5.

Contrast with the previous controlled #835 experiments from
December 9, documented by the original operator:

- Port disable for six seconds: new enumeration; dongle uptime
  12062.80 -> 12069.81 seconds (no reboot).
- Controller runtime D3hot for twelve seconds: new enumeration;
  uptime 12778.22 -> 12841.59 seconds (no reboot).
- Native RTC S3: uptime 29106.32 -> 30.83 seconds (confirmed
  dongle reboot; host boot ID unchanged).

This comparison supports a system-level recovery mechanism beyond
USB deauthorization or controller runtime suspension. Repeated
enumeration alone cannot prove all eight were dongle cold boots;
only the earlier recorded STATUS sample establishes a reboot.
Even that is not a direct VBUS measurement. Different devices may
respond differently to a shared power interruption. No new hardware
tests were performed, and no supported S0 power command was found.

## Follow-up #945: candidate BC-Link firmware communication layer

Returned to the EC A.8 offline disassembly. Microchip MEC1609/1609i
data sheet DS00002485A (2017), chapter 37, pp. 465–471, provides a
related ARC EC reference for BC-Link master instances, register
layout and transaction semantics. This is architectural prior art,
not an authoritative MEC5085 register map.

The existing GNU ARC linear disassembly contains 56 matches to
the related-chip master-instance base literals (42 for instance A,
14 for instance D). No matches for B/C were found by this literal
scan. This does not exclude computed addresses or incidental
matches in data. Nearby direct calls cluster around common
functions. Independent bounded disassembly of those functions
shows a low-level read-like path with two data reads, a write-like
path with address/data transfers, bounded completion polling,
and error handling. These patterns match the related-chip
manual and support identification of a candidate BC-Link
communication layer. Higher-level wrappers share the same
lower-level functions and add selection and status handling.

The next useful analysis is to compare call sites in the S3
policy path and the previously identified USB sharing path.
Do not infer actual companion register meaning or an S0 host
command from related-chip documentation. The exact MEC5085
and ECE5048 maps are still unverified. No hardware access
or execution of firmware was performed.

Reference:
https://www.microchip.com/content/dam/mchp/documents/OTH/ProductDocuments/DataSheets/00002485A.pdf

Existing private analysis artifact: the private offline analysis directory/ec-arc-disasm.txt.

## Companion bit-update abstraction and PowerShare connection

Independent bounded GNU ARC disassembly links the previously
identified USB sharing timer callback to two different peripheral
paths. One subordinate routine directly updates a main-controller
peripheral; the other calls a shared companion bit-update routine.
The latter obtains a byte through the candidate BC-Link read
wrapper, modifies a selected bit, and passes the byte through
the candidate write wrapper. The byte helpers share the same
controller-instance selection routine. This supports the existence
of a generic companion GPIO abstraction, not just the raw
communication layer.

A direct branch/call target scan of the linear disassembly found
91 candidates to the shared bit-update routine. The two byte
helpers have two and one direct references respectively. The
PowerShare-specific subordinate routines have four and two
direct references. These are static literal branch matches,
not a verified complete call graph; computed calls, misdecoded
data, and inlined operations can alter the counts.

The PowerShare timer path therefore uses both local and
companion peripherals. This does not yet establish which physical
pin or ordinary USB port any generic companion operation controls.
No trustworthy explicit S3/resume diagnostic label was found
in the image's printable strings. The next step is distinguishing
ordinary-port policy callers from PowerShare and other peripheral
uses of the shared abstraction, supported by the actual schematic
rather than guessed register semantics.

No device interaction, firmware execution or state change was
performed. The exact MEC5085/ECE5048 register maps and supported
S0 host control remain unverified.

## Companion call-graph coverage

The original EC A.8 SHA256 remains unchanged. Rechecked the
candidate board schematic sheet 35 against the two ordinary-port
enable nets; both terminate on the companion controller, consistent
with the earlier architecture correction. Printable firmware
diagnostics include GPIO state-change messages but do not name
either ordinary USB enable output. The USB card-detect diagnostic
is not evidence of a power-control mapping.

A read-only Ghidra call-reference audit of the previously identified
companion bit-update routine found 78 recognised call references,
70 assigned to 32 caller functions, 16 of which contain multiple
calls. The earlier GNU ARC count of 91 is for direct branch/call
candidates, not the same population as recognised Ghidra calls.
Eight recognised calls are outside recovered functions. Proximity
clustering of the raw 91 candidates is sensitive to the arbitrary
distance threshold and is not a substitute for function recovery.

A separate read-only call-graph traversal, with the independently
identified PowerShare entries seeded if necessary, found 22 of the
32 caller functions have a recognised parent, 19 have a grandparent,
and 18 have at least three levels of ancestry. Both known PowerShare
registration and callback roots reach the companion abstraction in
two recognised call edges. This independently corroborates the
previous bounded disassembly. It does not establish the ordinary
USB S3 path, as multi-call functions can also manage other devices.

Local reproducibility: on jLap, scripts CompanionCallSummary.java
and CompanionReachabilitySummary.java under the private offline analysis directory/scripts;
logs companion-calls.log and companion-reachability.log in the
parent directory. Both completed against the saved offline project
using analyzeHeadless -noanalysis -readOnly. No live hardware
access or firmware changes. Next, classify the remaining multi-call
functions by power-state context and recover missing caller boundaries
where justified. No supported host command has been established.

Schematic: https://manuals.plus/m/ba8761573de708ba42a16a2d91af898f8aa934e649edceab47d43804b6fabb7d.pdf

## State-dependent companion caller prioritization

The initial Ghidra operand-object scan undercounted gp-relative
references compared with independent ARC disassembly of the known
PowerShare registration and callback. Its zero-overlap result is
therefore not usable as negative evidence.

The alternative GNU ARC literal operand scan identifies a candidate
shared state byte used by the callback, with 113 references
(107 loads and six stores). Nearby comparison constants are
predominantly 1 and 3; 19 and 60 candidate comparisons respectively
within three disassembly lines of a load. This is a heuristic,
not register-level dataflow. The meaning of the values, including
whether they correspond to ACPI states, is unverified.

Correlating the 113 addresses with the saved Ghidra project found
89 decoded instructions, 57 assigned to 43 recovered functions,
and four of six candidate stores assigned to four functions.
Of the 16 known multi-call companion functions, four access the
candidate state directly, three have an immediate caller that does,
and seven in total access it themselves or through a caller up to
two levels above. These seven are priority candidates, not proof
that the remaining nine cannot perform USB power switching.

Local read-only analysis artifacts on jLap:
- scripts/CompanionStateSummary.java and companion-state.log
  (incomplete operand extraction; superseded for this analysis)
- state-ref-candidates.txt
- scripts/StateReferenceCoverage.java and state-coverage.log

Next research: establish the meaning of the state variable from
its writers, then compare relevant companion callers across
state transitions. No supported S0 interface, physical pin mapping
or VBUS measurement has been established. No live operations.

## Candidate state writers and separate transition field

Bounded inspection of the six candidate stores from the previous
GNU ARC scan establishes two assignments each of values 0, 1 and
3. No direct store of 2 was found; indirect stores are not excluded.
One value-0 path resets the stack and clears working memory, and
the other conditionally initializes state. One value-3 path resets
the stack and enters a recurring service loop. The two value-1
stores occur among event-dispatch blocks whose enclosing function
was not recovered by Ghidra. Do not label this byte as the literal
ACPI sleep state solely because value 3 occurs.

A second nearby state byte has four direct candidate stores and
two direct reads in the linear disassembly. One input-derived
assignment is followed by distinct handling of values 3 and 4.
Another assignment takes a function argument. This is a separate
candidate transition field, not established as an ACPI state or
a host-accessible interface. It warrants tracing alongside the
first state byte.

A bounded read-only Ghidra traversal (four call edges) of the
four recovered writer functions found the following candidate
companion caller coverage, in ascending writer-address order
excluding the two unrecovered blocks:

| Assigned value | Functions visited | Companion callers | Multi-call |
|---|---:|---:|---:|
| 3 | 88 | 5 | 4 |
| 3 | 16 | 0 | 0 |
| 0 | 117 | 6 | 3 |
| 0 | 94 | 3 | 1 |

These are function-level reachability counts, not proof of
execution after a specific store, or path-sensitive dataflow.
The unrecovered event-dispatch blocks remain an analysis gap.
The next useful work is recovery of the event-dispatch function
boundaries and correlation of the two state fields with the
known USB policy roots, before classifying ordinary-port callers.

Local analysis: scripts/StateWriterSummary.java and
state-writer.log in the private offline analysis directory. Saved offline project
used with -noanalysis -readOnly. No live hardware activity,
supported S0 command or physical pin mapping established.

## Recovered input-driven dispatcher

The two previously unassigned value-1 state stores belong to
one bounded dispatcher with an indirect jump through a constant
table. GNU ARC linear disassembly was interpreting that table
as instructions. Independent little-endian parsing of its 43
entries yields 12 distinct, aligned in-region targets, of which
the default target occupies 32 entries. Two additional explicit
branches precede the table dispatch. Seeding the independently
identified function entry in a read-only Ghidra analysis recovered
all 12 table targets in its body and both missing state stores.

A second read-only traversal of the recovered function's call
graph visited 60 functions within four edges, including five
functions which call the companion bit-update abstraction.
Two of the four secondary-state store locations belong to
functions in this visited set. This connects the two state
fields and companion I/O at the function-graph level, but does
not establish the execution path for any individual input,
the origin or meaning of the inputs, or an ordinary USB
power-switch operation. Do not treat the dispatch table as
a supported host API.

Local offline artifacts on jLap:
- scripts/DispatchCoverageSummary.java; dispatch-coverage.log
- scripts/DispatchReachSummary.java; dispatch-reach.log

Both ran against the saved EC A.8 project using analyzeHeadless
-noanalysis -readOnly, with temporary function recovery discarded.
Next: compare the existing PowerShare policy with the recovered
state-transition paths at a behavioral level, looking for
ordinary-port policy separately from general platform sequencing.
Actual switch mapping, supported S0 operation and electrical
VBUS behavior remain unverified. No live operations.

## Companion operation pairing and dispatcher separation

A deliberately conservative adjacent-instruction constant-argument
scan of the GNU ARC disassembly resolves 64 of the 91 previously
identified direct companion bit-update call/branch candidates.
These 64 sites use 28 distinct operation identifiers; 12 occur
with both Boolean values, five with zero only, eleven with one
only. Excluding delay-slot branch forms does not change the
resolved count. The known PowerShare subordinate helper contains
one of these identifiers and no other resolved site matches it.
Unresolved arguments, computed calls, data misdecodes and
shared wrappers prevent treating absence as proof.

Grouping the same sites by recovered Ghidra function ownership,
after seeding the dispatcher in a temporary read-only analysis:

| Region (four call edges) | Sites | Identifiers | Both values |
|---|---:|---:|---:|
| Recovered dispatcher | 10 | 10 | 0 |
| Known PowerShare roots | 1 | 1 | 0 |
| Function overlap of these regions | 0 | 0 | 0 |
| All recovered function bodies | 52 | 26 | 9 |

Six of the ten dispatcher-region identifiers have a matching
opposite-value site in a recovered function outside that region.
These are useful priority candidates for paired peripheral state
changes, not proof of a USB operation or path-sensitive
reversibility. A real board pin mapping remains necessary;
neither the physical USB power outputs nor a supported S0
host control operation have been established.

Local reproducibility: scripts/CompanionGroupSummary.java,
scripts/CompanionPairSummary.java, companion-site-groups.txt
(opaque operation group labels), companion-groups.log and
companion-pairs.log under the private offline analysis directory on jLap. Both headless
runs completed in read-only mode, discarding temporary analysis
changes. No firmware execution or live hardware operations.

## Schematic GPIO-bank correlation and alternative update abstraction

Visually rechecked candidate LA-A971P sheets 31, 32 and 35.
The ordinary rear-right switch enable USB_PWR_EN2# connects to
ECE5048 GPIOB0 (package A33); the right-side switch enable
USB_PWR_EN1# connects to GPIOB3 (A41). Both switches have
+5V_ALW inputs. This is a third-party schematic copy, not manufacturer-confirmed board provenance. These are schematic assignments, not a verified
jLap physical board or ECE5048 register map.

The shared single-bit helper takes an encoded operation identifier
whose low byte selects the bit; the prior adjacent-argument scan
resolves 64 sites, 28 identifiers across 11 candidate byte groups.
All observed bit selections are 0..7. None of those encoded groups contains
both bit 0 and bit 3, so the proposed encoded-group signature is not observed
by this scan. The mapping from encoded groups to physical GPIO banks is unknown, making this inconclusive for USB. Independently, temporary read-only Ghidra decompilation
completed for all 32 recovered callers, representing 70 recognised
calls with two arguments. It resolved 57 constant Boolean argument
pairs across eight candidate byte groups, again with no group
containing both bit positions. These are different, incomplete
populations; neither negative result excludes dynamic arguments,
other code paths, or a different interpretation of the identifier.

Bounded ARC disassembly additionally confirms a separate byte-mask
read-modify-write abstraction using the same BC-Link communication
wrappers, with set-mask and clear-mask helpers. Linear branch scans
find three candidate calls to the clear-mask helper, five to the
set-mask helper and three to the combined-mask operation (including
the wrappers). This supplies an alternative firmware mechanism for
updating multiple outputs without the single-bit helper; it is not
yet evidence that this mechanism controls either USB output.

Local offline script: CompanionConstantCoverage.java, log
companion-constant-coverage.log under the private offline analysis directory. The next
priority is comparing both update abstractions with
platform power transitions, rather than forcing a GPIO mapping
from the single-bit helper. No hardware interaction, runtime
command, or physical voltage measurement.

Source: https://manuals.plus/m/ba8761573de708ba42a16a2d91af898f8aa934e649edceab47d43804b6fabb7d.pdf

## Both update abstractions: comparative decompiler audit

The ECE5048 physical bank-to-encoded-group mapping is unknown.
Consequently the absence of a bit-0/bit-3 pair is inconclusive,
not evidence that the single-bit helper cannot control USB.
The schematic is a third-party candidate board drawing; the
installed board revision and pin assignments remain unverified.
Only the single previously recorded RTC S3 STATUS measurement
establishes a dongle reboot. The eight journal observations
establish re-enumeration only, not eight independent reboot proofs.

A read-only Ghidra decompiler audit compared all four update
helpers. Counts refer to recognized call references, not all
possible indirect calls:

| Helper | References | Assigned | Caller functions | Decompiled calls | Constant arguments |
|---|---:|---:|---:|---:|---:|
| Single-bit | 78 | 70 | 32 | 70 | 57 |
| Clear-mask | 3 | 1 | 1 | 1 | 0 |
| Set-mask | 5 | 2 | 2 | 2 | 0 |
| Combined-mask | 3 | 3 | 3 | 3 | 0 |

All recovered caller functions decompiled successfully. The
three mask helpers have six distinct caller functions in total
and zero immediate caller overlap with the single-bit helper.
Six decompiled mask calls did not resolve to fully constant
arguments under the current calling-convention model; this is
not proof that their actual arguments are dynamic. Four additional
mask references are outside recovered functions. Both abstractions
remain under consideration. No physical pin mapping, supported
S0 command or electrical VBUS measurement established.

Evidence hashes are in JLAP-USB-POWER-EVIDENCE.sha256. They identify
the exact local offline inputs and outputs; they do not substitute
for independent reproduction. Vendor firmware and private host
logs are not included in the repository. No hardware operations.

## Argument-quality audit and alternate register semantics

The previous fully-constant-argument criterion unnecessarily
excluded single-bit calls with a constant operation identifier
but a runtime Boolean value. A second read-only decompiler
audit recovers the following argument shapes (C = constant,
V = not recovered as constant):

| Helper | Argument shapes and counts |
|---|---|
| Single-bit | CC 57; CV 12; VV 1 |
| Clear-mask | VCC 1 |
| Set-mask | VCC 2 |
| Combined-mask | VVCV 1; VVVV 1; zero arguments recovered 1 |

Thus 69 of 70 decompiled single-bit calls have a constant
identifier. Repeating the group test without requiring a
constant Boolean increases the recovered byte groups from
eight to eleven, still with no group containing both candidate
bit positions. Physical bank mapping is unknown; this remains
inconclusive. The set/clear-mask calls have constant second
and third arguments in all three recovered calls, while the
controller-selection argument is not resolved. The combined
helper has at least one argument-recovery failure. Do not
interpret that call as a real zero-argument function.

Microchip ECE1117 DS00001860E (2020), sections 7.1.1–7.1.3,
pp.47–48, documents separate GPIO input, output and pin
configuration registers, including direction and polarity.
This is related-chip architectural prior art only. It supplies
a plausible alternative interpretation of the mask helpers:
pin configuration or other peripheral register updates, rather
than necessarily grouped output switching. The ECE5048 product
brief DS00001807A (2014), figure 1, confirms GPIO is behind
BC-Link but does not establish a compatible register map.

Both abstractions remain candidates; neither is a demonstrated
ordinary-port control path. The unresolved physical mapping,
exact silicon register semantics and absence of a documented
S0 interface are more consequential than simply increasing
call-graph coverage. No hardware operations.

References:
https://www.microchip.com/content/dam/mchp/documents/CPG/ProductDocuments/DataSheets/ECE1117-Data-Sheet-DS00001860E.pdf
https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/DataSheets/00001807A.pdf

The two new analysis scripts and logs are identified by hashes
in JLAP-USB-POWER-EVIDENCE.sha256.

## Recheck schematic endpoint and narrow the evidence gap

Reopened candidate drawing sheet 35 and visually traced both
ordinary-port enable nets. The side-port endpoint appears to
align with GPIOB2 rather than GPIOB3 in the available rendering.
The resolution is insufficient to confirm this correction, so
withdraw the earlier asserted B3/A41 association as a confirmed
pin assignment. The rear-right candidate remains B0. Neither
the physical PCB revision nor the encoded register-bank mapping
is verified.

A read-only Ghidra sensitivity run over the same 69 constant
identifiers and 11 encoded groups finds one group containing
bit positions 0 and 2, versus zero for positions 0 and 3.
This is not a physical GPIO mapping. It demonstrates that the
prior negative finding depends on an uncertain schematic
endpoint, so neither the single-bit nor mask path is excluded.
Do not infer register addresses or use them on live hardware.

Microchip's current ECE5048 product documentation still lists
the 2014 product brief, not a complete register specification.
Dell's model-specific setup documentation describes USB boot,
external USB, USB3 and PowerShare settings; generic Dell Command
Configure rear/side/numbered USB options do not establish
support on this model, physical VBUS behavior or an immediate
runtime effect. This is consistent with the earlier advertised
SMBIOS token audit and negative software-port-disable control.

Goal-directed next evidence: confirm the schematic endpoint
using a legible drawing and actual board revision, obtain the
manufacturer's companion GPIO register specification, and
separately verify VBUS with a noninvasive meter during already
approved recovery tests. A software-controlled external hub
with measured VBUS removal is a practical fallback, not proof
of native EC control. No live tests or settings changes were
performed. Preserve the known RTC S3 recovery workflow.

References:
https://www.microchip.com/en-us/product/ece5048
https://www.dell.com/support/manuals/no-no/latitude-e7250-ultrabook/late7250om-v2/alternativer-i-system-setup-systemoppsett?guid=guid-044855d3-181e-470d-a876-4b0ce63f5a03&lang=no-no
https://github.com/mvp/uhubctl

## Extended public documentation and same-companion prior art

Public searches on 2026-12-11 covered the exact ECE5048 part,
package variants, legacy SMSC documentation, distributor and
datasheet mirrors, related BC-Link companions, kernel drivers
and coreboot. No full ECE5048 register specification located.
Microchip lists the ECE5048 as end of life. Its 11-page brief
DS00001807A (5 Aug 2014) supersedes SMSC rev 0.21 (27 Sep 2012).
The earlier revision number supplies a more specific archive
search term, not evidence that a full specification is public.
ECE5028 DS00001800A is likewise a product brief (87 GPIOs
rather than 101); it is not a substitute register map.

New same-companion prior art: coreboot's Dell Latitude E7240
documentation identifies the MEC5075 and ECE5048 combination
on Compal LA-9431P, with USB and docking working but EC ACPI
incomplete. The original platform port is preserved at
22dc85ecf59e63e22b79d2302458975b71d5c393. This is evidence
of platform interoperability, not a replacement EC firmware
implementation or independent USB VBUS switching.

Related-chip reference: ECE1099 DS00002624A (2018) and the
2012 Linux MFD/GPIO driver patch provide independent evidence
of distinct GPIO input, output, configuration and interrupt
register groups. The driver is for a different companion
and transport implementation; no register compatibility is
established. The 2014 ECE5048 brief's block diagram places
GPIO behind BC-Link, with the LPC docking/UART configuration
path drawn separately.

A credible next source is Microchip technical support: ask
for the legacy ECE5048 full programming specification or
public GPIO register description and whether any compatible
companion documentation exists. Do not infer register
compatibility merely from shared family terminology.
No support case submitted. No hardware actions.

References:
https://www.microchip.com/en-us/product/ece5048
https://ww1.microchip.com/downloads/en/DeviceDoc/00001807A.pdf
https://www.microchip.com/en-us/product/ece5028
https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/DataSheets/00001800A.pdf
https://doc.coreboot.org/mainboard/dell/e7240.html
https://chromium.googlesource.com/chromiumos/third_party/coreboot/+/22dc85ecf59e63e22b79d2302458975b71d5c393%5E%21/
https://ww1.microchip.com/downloads/en/DeviceDoc/00002624A.pdf
https://lkml.iu.edu/1209.0/01548.html
https://sources.debian.org/src/linux/4.9.25-1/include/linux/mfd/smsc.h
https://www.microchip.com/en-us/support

## Further mirror search: specific unresolved attachment

A more targeted search of legacy SMSC filenames, distributor
mirrors and Polish, Russian and Chinese repair terminology found
a concrete attachment lead: Elektroda topic 3722271, post
18879608 (#5), 20 Aug 2020, lists ECE5048.pdf (778.66 KB).
The attachment requires normal forum login; its contents,
revision and page count have not been verified. Do not treat
this as a full register specification until inspected.

Scribd document 508960589, indexed as smsc-ceece5048,
contains the familiar DS00001807A product brief. Microchip's
Chinese cn571588.pdf likewise contains the 2014 brief.
The official 11-page brief's page 7 explicitly says it
replaces SMSC Rev 0.21, 27 Sep 2012; the revision history
is for the product brief, not evidence of a full datasheet.

AllDataSheet returned unrelated parts. GlobalSpec points
to manufacturer documentation; Y-IC's ECE5048-LZY.pdf is
a sales/inventory sheet, not a programming reference.
Jotrin advertises technical documentation but no accessible
document link was exposed. Internet Archive CDX and item
search requests were inaccessible in this search environment;
this is not a finding that their archive has no copies.

Additional comparison platform: the E7470 LA-C461P
schematic listing identifies both MEC5085 and ECE5048.
A comparison of independently documented board designs
could help validate physical pin naming, not register
compatibility. No live operations.

References:
https://www.elektroda.pl/rtvforum/topic3722271.html
https://www.scribd.com/document/508960589/smsc-ceece5048
https://ww1.microchip.com/downloads/cn/DeviceDoc/cn571588.pdf
https://www.jotrin.com/product/parts/ECE5048_LZY
https://www.y-ic.com/pdf/30c5313436/ECE5048-LZY.pdf
https://eletronicabr.com/en/files/file/66450-service-manual-dell-latitude-e7470-board-and-e7470-la-c461p-ls-rev-10-schematic-board-mec5085-ece5048/
