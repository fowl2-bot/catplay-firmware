# V851SE E230 AVC PARAM_1 width field (#864)

## Evidence

Stock V851SE OTA SHA256
f85bf6c8630376fe52619d6de5dc9a31c7b1a046dd8873bb60c6837e3b085c60
(`catplay-reference/vendor/firmware/v851se/se_202507291728.swu`),
SquashFS offset 9904632. Extract only usr/lib/libsdvenc.so with
unsquashfs -processors 1 -offset 9904632 -cat. ELF SHA256
a99a503831a6216c62aa92f19cccc0380aaafdb84390c6c2c3cbf176df8eb594.
Use GNU ARM objdump 2.44; no vendor execution or binary redistribution.

The following is a data-flow analysis of the exact ARM ELF. Addresses
are ELF virtual addresses. The older public VencBaseConfig declaration
(aodzip/libcedarc, include/vencoder.h) and Allwinner's current V861
encoder guide corroborate the leading field layout on ARM EABI:
one byte flag plus padding, input width and height at +4/+8,
destination width and height at +12/+16, input stride at +20.
These references establish the leading field layout, not a complete
binary-compatible structure or E230 register specification.

* H264InitVer2 at 0x14077c copies 68 bytes of base configuration to
  ctx+0x1188 (0x140794..0x1407bc). Rotation 90/270 swaps destination
  dimensions (0x1407d0..0x1407e4).
* 0x140adc loads ctx+0x1194 (destination width), 0x140ae8 adds 15,
  0x140afc shifts right 4 and 0x140b10 stores the resulting
  macroblock width at ctx+0x11e8.
* h264InitRegInfo at 0x13feb0 reads that width at 0x13fed0.
  At 0x13fedc, 0x13feec and 0x13fef4 it computes
  ((width_mbs+3)>>2)+47. The literal at 0x140264 is 0xaaaaaaab.
  UMULL at 0x13ff6c and high-word LSR #5 at 0x13ff74 implement
  unsigned division by 48. BFI at 0x13ff7c sets bits 2..5 of
  byte ctx+0x1281, stored at 0x13ff88.
* H264InitVer2 sets ctx+0xb4 to VE base + 0xb00 (0x140890..0x140894).
  h264_config_registers loads that base at 0x142cc8, loads the
  word ctx+0x1280 at 0x142dcc and writes it at base+8 at
  0x142dd8. This is the AVC PARAM_1 register and the field is bits
  10..13, matching the existing driver macro.

Thus the initial vendor field is ceil(ceil(ceil(dst_width/16)/4)/48),
equivalent to ceil(dst_width/3072) for positive normal picture widths.
It is not ceil(input stride bytes / 16 / 48). The vendor
init_dynamicMe_ver2 also ORs bits into PARAM_1; this evidence does
not establish every later update or every register bit. For the
800-pixel case the initial field is already 1.

| Width | Existing NV12 stride formula | Existing RGBA stride formula | Vendor initial |
|---:|---:|---:|---:|
| 320 | 1 | 2 | 1 |
| 800 | 2 | 5 | 1 |
| 1280 | 2 | 7 | 1 |
| 1920 | 3 | 10 | 1 |
| 3072 | 4 | 16 (field truncates) | 1 |
| 3840 | 5 | 20 (field truncates) | 2 |

The table uses tightly packed 16/64-byte-aligned strides, not a
claim that every geometry is supported by the dongle.

## Candidate correction and verification

Apply only on the E230 V853/V851SE branch. Use existing encoded
width_mbs (no scaling in this driver) and preserve the legacy V2
expression for other devices. Do not change ISP stride, DMA
allocation, addresses, or other bits. The trace analyser retains
the original #459 source and pixel hypotheses for old captures
and separately reports the stock initializer candidate.

Run:
    python3 tools/cedrus-driver-tests/test-para1-width.py
    python3 tools/cedrus-driver-tests/test-para1-width.py --vendor-elf /private/libsdvenc.so
    python3 tools/cedrus-driver-tests/test-e230-trace.py

The optional binary check verifies the stock SHA and selected
file-backed instructions; the C test compiles the actual changed
driver assignment and checks all widths 1..4096 with six stride
variants, both E230 and legacy. This is a static/source correction,
not a proven fix for either #864's IOMMU fault or #835's buffer-zero
overwrite. No device access, firmware flashing, reboot, or
replacement-kernel build. Coordinate a subsequent isolated
RAM-only A/B test with #835, do not replace the already prepared
diagnostic image implicitly.

References (leading struct layout only):
https://github.com/aodzip/libcedarc/blob/master/include/vencoder.h
https://docs.allwinnertech.com/docs/soc/v861-tina-linux/en/venc/allwinner-developer-guide-linux-encoder-zh/
