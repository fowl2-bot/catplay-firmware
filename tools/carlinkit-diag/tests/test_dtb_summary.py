"""Offline tests for FDT inspection; contains no private firmware or board data."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import runpy
import struct
import unittest


MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "dtb-summary.py"))
parse_dtb = MODULE["parse_dtb"]
print_summary = MODULE["print_summary"]


def word(value):
    return struct.pack(">I", value)


def padded(data):
    return data + b"\0" * ((-len(data)) % 4)


def sample_dtb():
    names = ("model", "#address-cells", "#size-cells", "device_type", "reg", "compatible",
             "phandle", "allwinner,pins", "pinctrl-0")
    strings = b""
    offsets = {}
    for name in names:
        offsets[name] = len(strings)
        strings += name.encode() + b"\0"

    def begin(name):
        return word(1) + padded(name.encode() + b"\0")

    def prop(name, data):
        return word(3) + word(len(data)) + word(offsets[name]) + padded(data)

    structure = b"".join((
        begin(""),
        prop("model", b"V851SE test board\0"),
        prop("compatible", b"allwinner,v851se\0"),
        prop("#address-cells", word(1)),
        prop("#size-cells", word(1)),
        begin("memory@40000000"),
        prop("device_type", b"memory\0"),
        prop("reg", word(0x40000000) + word(0x04000000)),
        word(2),
        begin("pinctrl@0"),
        prop("phandle", word(42)),
        prop("allwinner,pins", b"PC0\0PC2\0PC3\0"),
        word(2),
        begin("spi@0"),
        prop("pinctrl-0", word(42)),
        word(2),
        word(2),
        word(9),
    ))
    offset_struct = 40 + 16
    offset_strings = offset_struct + len(structure)
    total = offset_strings + len(strings)
    header = struct.pack(">10I", 0xD00DFEED, total, offset_struct, offset_strings,
                         40, 17, 16, 0, len(strings), len(structure))
    return header + bytes(16) + structure + strings


class DtbSummaryTests(unittest.TestCase):
    def test_model_and_64mib_ram(self):
        nodes = parse_dtb(sample_dtb())
        self.assertEqual(nodes["/"]["model"], b"V851SE test board\0")
        output = StringIO()
        with redirect_stdout(output):
            print_summary(nodes, r"memory")
        self.assertIn("V851SE test board", output.getvalue())
        self.assertIn("64 MiB", output.getvalue())
        self.assertIn("allwinner,v851se", output.getvalue())

    def test_pinctrl_phandle_resolves_only_pin_names(self):
        nodes = parse_dtb(sample_dtb())
        output = StringIO()
        with redirect_stdout(output):
            print_summary(nodes, r"spi@0")
        self.assertIn("pinctrl-0=PC0,PC2,PC3", output.getvalue())

    def test_bad_magic_rejected(self):
        data = bytearray(sample_dtb())
        data[0:4] = word(0)
        with self.assertRaisesRegex(ValueError, "not a flattened device tree"):
            parse_dtb(bytes(data))

    def test_truncated_section_rejected(self):
        data = sample_dtb()[:-8]
        with self.assertRaisesRegex(ValueError, "bounds"):
            parse_dtb(data)


if __name__ == "__main__":
    unittest.main()
