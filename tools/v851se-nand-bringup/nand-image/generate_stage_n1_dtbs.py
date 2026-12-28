#!/usr/bin/env python3
"""Generate and verify the Stage-N1 RAM-preview and NAND-MTD device trees."""
import re

from verify_nand_layout import (BASE_DTB_HASH, DIAG, DTC, FLASHER_PARTITIONS, FLASHER_VARIANT,
                                NAND, OUT, PARTITIONS, SPI, VARIANTS, pinned, run, verify_dtb)


def generate(out=OUT, *, variants=VARIANTS):
    out.mkdir(parents=True, exist_ok=True)
    base = DIAG / "board-ram-only-l3b.dtb"
    pinned(base, 20038, BASE_DTB_HASH)
    verify_dtb(base, "ram-preview")
    dts = run(DTC, "-I", "dtb", "-O", "dts", base, cwd=out)
    nand_dts, count = re.subn(r'(\n\s*)flash@0(\s*\{\s*compatible = "spi-nand";)',
                             r"\1spi-nand@0\2", dts)
    if count != 1:
        raise ValueError("base DTS has an unexpected SPI NAND node")
    for variant in variants:
        if variant == "ram-preview":
            source = dts + f'\n&{{{SPI}}} {{ status = "disabled"; }};\n'
        else:
            parts = FLASHER_PARTITIONS if variant == FLASHER_VARIANT else PARTITIONS
            # Preserve the exact pinmux, sampling, frequencies and bus widths.
            partitions = "\n".join(
                f'        {name}@{start:x} {{ label = "{name}"; reg = <0x{start:08x} 0x{end-start:08x}>;'
                + (" read-only;" if readonly else "") + " };"
                for name, start, end, readonly in parts
            )
            source = nand_dts + f"""
&{{{SPI}}} {{ status = "okay"; }};
&{{{NAND}}} {{
    partitions {{
        compatible = "fixed-partitions";
        #address-cells = <1>;
        #size-cells = <1>;
{partitions}
    }};
}};
"""
        path = out / f"board-{variant}.dts"
        dtb = path.with_suffix(".dtb")
        path.write_text(source)
        run(DTC, "-I", "dts", "-O", "dtb", "-o", dtb, path, cwd=out)
        checked = verify_dtb(dtb, variant)
        (out / f"board-{variant}.decompiled.dts").write_text(checked)


if __name__ == "__main__":
    generate()
