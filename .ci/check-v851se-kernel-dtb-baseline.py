#!/usr/bin/env python3
"""Compare two *public build DTBs* at semantic property level, fail closed.

This deliberately ignores FDT padding/header metadata and differing source
format but requires identical nodes/properties, except for the five *known*
experimental V851SE fixes. An optional bootargs allowance accounts for the
real Yocto build's C2A_BOOTARGS CPP define; absence is never silently treated
as a hardware change. Not a hardware validation or permission to publish FDTs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import runpy

READER = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                           'tools/carlinkit-diag/dtb-summary.py'))['parse_dtb']
EXPECTED_PATCHES = {
    ('/dcxo-clk', 'clock-frequency'): (None, (24000000).to_bytes(4, 'big')),
    ('/soc/interrupt-controller@3021000', '#address-cells'): (None, (0).to_bytes(4, 'big')),
    ('/soc/pinctrl@2000000', '#address-cells'): (None, (0).to_bytes(4, 'big')),
    ('/soc/spi@4025000', 'allwinner,sample-delay'): (None, (27).to_bytes(4, 'big')),
    ('/soc/spi@4025000', 'allwinner,sample-mode'): (None, (1).to_bytes(4, 'big')),
}


def require(cond: bool, detail: str) -> None:
    if not cond:
        raise AssertionError(detail)


def compare(previous: bytes, candidate: bytes, *, expected_bootargs: str | None = None) -> dict:
    old = READER(previous)
    new = READER(candidate)
    if expected_bootargs is not None:
        require(len(expected_bootargs) <= 4096 and all(32 <= ord(c) <= 126 for c in expected_bootargs),
                'Invalid expected build bootargs')
    allowed = dict(EXPECTED_PATCHES)
    if expected_bootargs is not None:
        # Genuine older integration had /chosen with a rootfs commandline;
        # standalone DTS compilation omits it unless bootargs are supplied.
        # Permit its removal *only* when explicitly named and matched.
        bootarg_bytes = expected_bootargs.encode('ascii') + b'\0'
        allowed[('/chosen', 'bootargs')] = (bootarg_bytes, None)
    differences = {}
    for path in sorted(old.keys() | new.keys()):
        old_props = old.get(path, {})
        new_props = new.get(path, {})
        for key in sorted(old_props.keys() | new_props.keys()):
            before, after = old_props.get(key), new_props.get(key)
            if before != after:
                differences[(path, key)] = (before, after)
    require(all(key in allowed and values == allowed[key] for key, values in differences.items()),
            'Unexpected compiled DTB property change(s): ' + ', '.join(
                f'{node}:{prop}' for (node, prop) in differences if
                (node, prop) not in allowed or differences[(node, prop)] != allowed[(node, prop)]))
    require(EXPECTED_PATCHES.keys() <= differences.keys(),
            'Expected compiled DTB correction missing: ' + ', '.join(
                f'{node}:{prop}' for node, prop in sorted(EXPECTED_PATCHES.keys() - differences.keys())))
    if expected_bootargs is None:
        require(old.keys() == new.keys(), 'Unexpected DTB node added or removed')
    else:
        require(old.keys() - new.keys() <= {'/chosen'} and not (new.keys() - old.keys()),
                'Unexpected DTB node added or removed')
        # The only variable node is a single-property /chosen. If it exists,
        # its actual bootargs are compared normally above and must not change.
        if '/chosen' not in new:
            require(old.get('/chosen') == {'bootargs': expected_bootargs.encode('ascii') + b'\0'},
                    'Baseline /chosen has additional or incorrect properties')
    return {'baseline_sha256': hashlib.sha256(previous).hexdigest(),
            'candidate_sha256': hashlib.sha256(candidate).hexdigest(),
            'allowed_property_changes': sorted(node + ':' + prop for node, prop in differences),
            'baseline_node_count': len(old), 'candidate_node_count': len(new),
            'not_hardware_tested': True, 'not_flashable': True}


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('baseline', type=Path, help='verified previous public Yocto DTB')
    cli.add_argument('candidate', type=Path, help='recompiled public candidate DTB')
    cli.add_argument('--previous-bootargs', help='only if baseline had a build-injected command line')
    args = cli.parse_args()
    print(json.dumps(compare(args.baseline.read_bytes(), args.candidate.read_bytes(),
                             expected_bootargs=args.previous_bootargs), indent=2))


if __name__ == '__main__':
    main()
