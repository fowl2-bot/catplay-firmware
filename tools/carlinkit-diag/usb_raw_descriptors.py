#!/usr/bin/env python3
"""Offline-only USB binary descriptor parser for a privately saved sysfs dump.

Never accesses a USB device or performs network/ADB operations. Prints only
numeric descriptor structure and SHA-256, never USB strings, serials or paths.
The raw bytes stay private and outside Git.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys


class InvalidDescriptor(ValueError):
    pass


def _walk(data, begin, end):
    i = begin
    while i < end:
        if i + 2 > end or data[i] < 2 or i + data[i] > end:
            raise InvalidDescriptor("malformed or truncated descriptor")
        length = data[i]
        yield data[i:i + length]
        i += length
    if i != end:
        raise InvalidDescriptor("descriptor boundary mismatch")


def parse_raw(data):
    if not isinstance(data, bytes) or len(data) > 2_000_000 or len(data) < 18:
        raise InvalidDescriptor("invalid input size")
    if data[0] != 18 or data[1] != 1:
        raise InvalidDescriptor("missing standard device descriptor")
    vendor = int.from_bytes(data[8:10], "little")
    product = int.from_bytes(data[10:12], "little")
    if (vendor, product, data[17]) != (0x05ac, 0x12a8, 4):
        raise InvalidDescriptor("unexpected USB identity/configuration count")
    configs = []
    pos = 18
    for expected in range(1, 5):
        if pos + 9 > len(data) or data[pos] != 9 or data[pos + 1] != 2:
            raise InvalidDescriptor("configuration header missing")
        total = int.from_bytes(data[pos + 2:pos + 4], "little")
        count = data[pos + 4]
        value = data[pos + 5]
        if value != expected or total < 9 or pos + total > len(data):
            raise InvalidDescriptor("configuration value/length invalid")
        descriptors = list(_walk(data, pos, pos + total))
        if descriptors[0][1] != 2:
            raise InvalidDescriptor("configuration does not start with header")
        interface_numbers = set()
        tuples = set()
        endpoints = Counter()
        declared_endpoints = {}
        current = None
        types = Counter()
        for d in descriptors[1:]:
            kind = d[1]
            types[kind] += 1
            if kind == 1 or kind == 2:
                raise InvalidDescriptor("nested device/configuration header")
            if kind == 4:
                if len(d) < 9:
                    raise InvalidDescriptor("short interface descriptor")
                current = (d[2], d[3])
                if current in tuples:
                    raise InvalidDescriptor("duplicate interface alternate setting")
                tuples.add(current)
                interface_numbers.add(d[2])
                declared_endpoints[current] = d[4]
            if kind == 5:
                if len(d) < 7 or current is None:
                    raise InvalidDescriptor("orphan/short endpoint descriptor")
                endpoints[current] += 1
        if len(interface_numbers) != count:
            raise InvalidDescriptor("interface count mismatch")
        if any(endpoints[k] != n for k, n in declared_endpoints.items()):
            raise InvalidDescriptor("endpoint count mismatch")
        configs.append({"value": value, "total_bytes": total,
                        "interfaces": count, "alternate_settings": len(tuples),
                        "endpoints": sum(endpoints.values()),
                        "class_specific_descriptors": sum(n for k, n in types.items() if k not in (4, 5))})
        pos += total
    if pos != len(data):
        raise InvalidDescriptor("trailing descriptors/bytes")
    return {"mode": "offline_binary_descriptor_validation_only",
            "vendor_id": "05ac", "product_id": "12a8",
            "length": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "configurations": configs, "complete": True,
            "proves_usb_functionality": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("private_raw_capture", type=Path)
    args = parser.parse_args(argv)
    try:
        raw = args.private_raw_capture.read_bytes()
        result = parse_raw(raw)
    except (OSError, InvalidDescriptor):
        print("Invalid/incomplete private raw USB descriptor capture", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
