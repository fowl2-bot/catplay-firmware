#@category V851SE
# Ghidra Jython post-script, run ONLY on the privately extracted exact stock adbd.
# Reports allowlisted string references and containing functions, not decompiled
# private code, bytes, all strings, credentials or device-specific data.
# No changes to target hardware. Ghidra may analyse a private imported copy.

from __future__ import print_function
import jarray

TARGETS = [
    ("usb_g1_udc", "/sys/kernel/config/usb_gadget/g1/UDC"),
    ("usb_ffs_ep0", "/dev/usb-ffs/adb/ep0"),
    ("usb_udc_class", "/sys/class/udc"),
    ("tcp_property", "service.adb.tcp.port"),
    ("tcp_env", "ADB_TRANSPORT_PORT"),
]
MAX_OCCURRENCES = 15
MAX_REFERENCES = 50

memory = currentProgram.getMemory()
listing = currentProgram.getListing()
fm = currentProgram.getFunctionManager()
rm = currentProgram.getReferenceManager()


def occurrences(marker):
    needle = jarray.array([ord(ch) for ch in marker], "b")
    cursor = currentProgram.getMinAddress()
    result = []
    while len(result) < MAX_OCCURRENCES:
        monitor.checkCancelled()
        found = memory.findBytes(cursor, needle, None, True, monitor)
        if found is None:
            break
        result.append(found)
        cursor = found.add(1)
    return result


def refs_at(address):
    found = []
    try:
        for r in rm.getReferencesTo(address):
            found.append(r)
            if len(found) >= MAX_REFERENCES:
                break
    except Exception:
        pass
    return found


print("STOCK_ADBD_STATIC_XREF_BEGIN; behavior_not_inferred_from_strings")
print("project_binary_must_have_passed_exact_rootfs_provenance_check")
for label, marker in TARGETS:
    addresses = occurrences(marker)
    print("MARKER %s occurrences=%d" % (label, len(addresses)))
    seen = set()
    count = 0
    for start in addresses:
        print("  literal_address=%s" % start)
        # Some ARM references target the middle of a literal, not its beginning.
        for offset in range(min(len(marker), 64)):
            loc = start.add(offset)
            for ref in refs_at(loc):
                source = ref.getFromAddress()
                source_string = str(source)
                if source_string in seen:
                    continue
                seen.add(source_string)
                containing = fm.getFunctionContaining(source)
                fn_addr = str(containing.getEntryPoint()) if containing else "none"
                ins = listing.getInstructionContaining(source)
                mnemonic = ins.getMnemonicString() if ins else "unresolved"
                print("  xref_from=%s function_entry=%s mnemonic=%s" %
                      (source_string, fn_addr, mnemonic))
                count += 1
                if count >= MAX_REFERENCES:
                    break
            if count >= MAX_REFERENCES:
                break
        if count >= MAX_REFERENCES:
            break
    print("  xrefs_reported=%d" % count)

print("STOCK_ADBD_STATIC_XREF_END")
print("MANUAL_REVIEW_REQUIRED: for each xref trace actual open/write/call path,"
      " any UDC owner checks and network/FunctionFS init order; absence of a"
      " direct xref does not prove no binding, and a literal does not prove writes")
