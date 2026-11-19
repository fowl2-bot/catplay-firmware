"""FIT hash + memory tests using real libfdt on synthetic FDT structures.

No firmware payloads or private images. The small FDT *fixture encoder* only
creates minimal fixtures; verification uses upstream libfdt (not this encoder).
"""
from __future__ import annotations

import importlib.util
import gzip
import os
from pathlib import Path
import struct
import unittest
import zlib

SCRIPT = Path(__file__).with_name('check-v851se-fit.py')
spec = importlib.util.spec_from_file_location('v851se_fit_check', SCRIPT)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

PAYLOAD = b'synthetic-v851se-kernel-1234'
CONFIG = (Path(__file__).resolve().parents[2] /
          'meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig').read_text()


def fixture(*, hash_algo='crc32', hash_value=None, hash_ignored=False,
            include_hash=True, external=False, load=0x40008000,
            entry=0x40008000, malformed=False, data_position=False,
            external_offset=0, default_name='conf-1', reference='kernel-1',
            include_kernel_ref=True, memory_start=None,
            memory_size=0x04000000, memory_reg=None,
            board_compatible='catplay,v851se-yunlian', reserved=False,
            image_payload: bytes | None = None, compression=None,
            conf_description='Synthetic V851SE FIT config',
            extra_config_reference=None, extra_config_description='Alternative FIT config',
            firmware_ref=None, bootargs=None, ramdisk_ref=None,
            image_type='kernel') -> bytes:
    """Produce a small FDT fixture with real libfdt-compatible structure."""
    payload = PAYLOAD if image_payload is None else image_payload
    strings = bytearray()
    names: dict[str, int] = {}
    structure = bytearray()

    def emit(n):
        structure.extend(struct.pack('>I', n))

    def pad():
        structure.extend(b'\x00' * (-len(structure) % 4))

    def start(name):
        emit(1)
        structure.extend(name.encode() + b'\x00')
        pad()

    def end():
        emit(2)

    def prop(name, value):
        if name not in names:
            names[name] = len(strings)
            strings.extend(name.encode() + b'\x00')
        emit(3)
        structure.extend(struct.pack('>II', len(value), names[name]))
        structure.extend(value)
        pad()

    start('')
    if memory_start is not None:
        prop('#address-cells', struct.pack('>I', 1))
        prop('#size-cells', struct.pack('>I', 1))
        prop('compatible', board_compatible.encode() + b'\x00')
        start('memory@%x' % memory_start)
        prop('device_type', b'memory\x00')
        prop('reg', memory_reg if memory_reg is not None
             else struct.pack('>II', memory_start, memory_size))
        end()
        if reserved:
            start('reserved-memory')
            prop('#address-cells', struct.pack('>I', 1))
            prop('#size-cells', struct.pack('>I', 1))
            prop('ranges', b'')
            start('cma')
            prop('size', struct.pack('>I', 0x1000000))
            prop('reusable', b'')
            end()
            end()
    if bootargs is not None:
        start('chosen')
        prop('bootargs', bootargs.encode() + b'\x00')
        end()
    start('images')
    start('kernel-1')
    if image_type is not None:
        prop('type', image_type.encode() + b'\x00')
    if compression is not None:
        prop('compression', compression.encode() + b'\x00')
    if external:
        prop('data-position' if data_position else 'data-offset',
             struct.pack('>I', 0 if not data_position else 0xffffff00))
        prop('data-size', struct.pack('>I', len(payload)))
    else:
        prop('data', payload)
    prop('load', struct.pack('>I', load))
    prop('entry', struct.pack('>I', entry))
    if include_hash:
        start('hash-1')
        prop('algo', hash_algo.encode() + b'\x00')
        if hash_ignored:
            prop('ignore', b'')
        value = (struct.pack('>I', zlib.crc32(payload)) if hash_value is None else hash_value)
        prop('value', value)
        end()
    end()
    end()
    start('configurations')
    prop('default', default_name.encode() + b'\x00')
    start('conf-1')
    if conf_description is not None:
        prop('description', conf_description.encode() + b'\x00')
    if include_kernel_ref:
        prop('kernel', reference.encode() + b'\x00')
    if firmware_ref is not None:
        prop('firmware', firmware_ref.encode() + b'\x00')
    if ramdisk_ref is not None:
        prop('ramdisk', ramdisk_ref.encode() + b'\x00')
    end()
    if extra_config_reference is not None:
        start('conf-2')
        if extra_config_description is not None:
            prop('description', extra_config_description.encode() + b'\x00')
        prop('kernel', extra_config_reference.encode() + b'\x00')
        end()
    end()
    end()
    emit(9)
    rsv = b'\x00' * 16
    struct_off = 40 + len(rsv)
    strings_off = struct_off + len(structure)
    total = strings_off + len(strings)
    header = struct.pack('>10I', 0xD00DFEED, total,
                         struct_off, strings_off, 40, 17, 16, 0,
                         len(strings), len(structure))
    image = header + rsv + structure + strings
    if external:
        image += b'\x00' * (-len(image) % 4) + (b'\x00' * external_offset) + payload
        if data_position:
            # Patch test fixture's placeholder data-position in FDT header.
            # This is fixture assembly, not part of the parser under test.
            needle = struct.pack('>I', 0xffffff00)
            assert image.count(needle) == 1
            image = image.replace(needle, struct.pack('>I', (total + 3 & ~3) + external_offset))
    if malformed:
        image = image[:total - 4] + image[total:]
    return image


class FitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.libfdt = os.environ.get('V851SE_LIBFDT') or mod.find_library('fdt')
        if not cls.libfdt:
            raise unittest.SkipTest('upstream libfdt library not installed')

    def verify(self, data):
        return mod.verify_fit(data, CONFIG, self.libfdt)

    def test_report_load_ranges_with_no_private_names(self):
        result = self.verify(fixture())
        placements = result['memory']['explicit_load_placements']
        self.assertEqual(placements, [{
            'role': 'kernel', 'start': '0x40008000',
            'end_exclusive': hex(0x40008000 + len(PAYLOAD)),
            'load_bytes': len(PAYLOAD), 'stored_bytes': len(PAYLOAD),
            'compression': 'none',
        }])
        self.assertNotIn('kernel-1', str(result['memory']))

    def test_gzip_report_uses_expanded_load_footprint(self):
        payload = b'X' * 4096
        result = self.verify(fixture(image_payload=gzip.compress(payload),
                                     compression='gzip'))
        place = result['memory']['explicit_load_placements'][0]
        self.assertEqual(place['load_bytes'], len(payload))
        self.assertLess(place['stored_bytes'], place['load_bytes'])
        self.assertEqual(place['compression'], 'gzip')

    def test_private_image_types_are_redacted_to_other(self):
        result = self.verify(fixture(image_type='private-impl-firmware'))
        self.assertEqual(result['memory']['explicit_load_placements'][0]['role'], 'other')
        self.assertNotIn('private-impl-firmware', str(result))

    def test_valid_embedded_crc(self):
        result = self.verify(fixture())
        self.assertEqual(result['image_count'], 1)
        self.assertEqual(result['hash_count'], 1)
        self.assertEqual(result['algorithms'], ['crc32'])
        self.assertFalse(result['signed_or_authenticated'])
        self.assertFalse(result['flashable'])

    def test_valid_external_crc(self):
        result = self.verify(fixture(external=True))
        self.assertEqual(result['hash_count'], 1)

    def test_missing_hash_rejected(self):
        with self.assertRaisesRegex(ValueError, 'missing mandatory hash'):
            self.verify(fixture(include_hash=False))

    def test_hash_ignore_rejected(self):
        with self.assertRaisesRegex(ValueError, 'ignored FIT image hash'):
            self.verify(fixture(hash_ignored=True))

    def test_wrong_digest_rejected(self):
        with self.assertRaisesRegex(ValueError, 'payload hash mismatch'):
            self.verify(fixture(hash_value=b'\x00\x00\x00\x00'))

    def test_unconfigured_sha256_rejected(self):
        with self.assertRaisesRegex(ValueError, 'SHA256 is unsupported'):
            self.verify(fixture(hash_algo='sha256'))

    def test_valid_external_absolute_position(self):
        result = self.verify(fixture(external=True, data_position=True))
        self.assertEqual(result['hash_count'], 1)

    def test_external_data_offset_mismatch_rejected(self):
        # Encoder puts payload four bytes after the declared offset.
        with self.assertRaisesRegex(ValueError, 'payload hash mismatch'):
            self.verify(fixture(external=True, external_offset=4))

    def test_external_data_truncation_rejected(self):
        with self.assertRaisesRegex(ValueError, 'FIT external data exceeds'):
            self.verify(fixture(external=True)[:-1])

    def test_invalid_fdt_header_rejected(self):
        bad = bytearray(fixture())
        bad[0] = 0
        with self.assertRaisesRegex(ValueError, 'not an FDT/FIT header'):
            self.verify(bytes(bad))

    def test_valid_gzip_expanded_size_is_checked(self):
        expanded = b'kernel' * 400
        result = self.verify(fixture(image_payload=gzip.compress(expanded),
                                     compression='gzip'))
        self.assertEqual(result['memory']['gzip_images_decompressed_and_bounded'], 1)
        self.assertEqual(result['memory']['validated_gzip_expanded_bytes'], len(expanded))

    def test_gzip_expansion_crosses_stage_even_when_compressed_fits(self):
        compressed = gzip.compress(b'X' * 16000)
        self.assertLess(len(compressed), 0x1000)
        with self.assertRaisesRegex(ValueError, 'staged FIT'):
            self.verify(fixture(image_payload=compressed, compression='gzip',
                                load=0x40fff000, entry=0x40fff000))

    def test_gzip_expansion_exceeds_64mb_even_when_compressed_fits(self):
        compressed = gzip.compress(b'X' * 4096)
        with self.assertRaisesRegex(ValueError, '64 MiB'):
            self.verify(fixture(image_payload=compressed, compression='gzip',
                                load=0x43ffff00, entry=0x43ffff00))

    def test_gzip_expansion_over_bootm_limit_is_bounded(self):
        compressed = gzip.compress(b'X' * (0x1000000 + 1), compresslevel=9)
        self.assertLess(len(compressed), 0x100000)
        with self.assertRaisesRegex(ValueError, 'decompressed FIT image exceeds'):
            self.verify(fixture(image_payload=compressed, compression='gzip'))

    def test_gzip_source_destination_overlap_rejected(self):
        compressed = gzip.compress(b'X' * 8192)
        with self.assertRaisesRegex(ValueError, 'gzip scratch input overlaps'):
            self.verify(fixture(image_payload=compressed, compression='gzip',
                                load=0x42000000, entry=0x42000000))

    def test_malloc_arena_overlap_rejected(self):
        with self.assertRaisesRegex(ValueError, 'SPL malloc arena'):
            self.verify(fixture(load=0x43afff00, entry=0x43afff00,
                                image_payload=b'X' * 4096))

    def test_large_embedded_fit_header_requires_fallback_model(self):
        result = self.verify(fixture(image_payload=b'X' * (0x100000 + 128)))
        self.assertTrue(result['memory']['fit_header_exceeds_spl_malloc_simple_budget'])
        self.assertFalse(result['memory']['fit_header_runtime_allocation_verified'])
        self.assertEqual(result['memory']['spl_malloc_arena_start'], '0x43b00000')

    def test_large_embedded_fit_header_fallback_alias_rejected(self):
        with self.assertRaisesRegex(ValueError, 'FIT header fallback buffer overlaps'):
            self.verify(fixture(image_payload=b'X' * (0x100000 + 128),
                                load=0x42000000, entry=0x42000000))

    def test_changed_malloc_arena_config_is_unreviewed(self):
        different = CONFIG + '\nCONFIG_SPL_STACK_R_MALLOC_SIMPLE_LEN=0x200000\n'
        with self.assertRaisesRegex(ValueError, 'unreviewed V851SE malloc'):
            mod.verify_fit(fixture(), different, self.libfdt)

    def test_gzip_unreviewed_scratch_location_config_rejected(self):
        compressed = gzip.compress(b'X' * 8192)
        unreviewed = CONFIG + '\nCONFIG_SYS_LOAD_ADDR=0x43000000\n'
        with self.assertRaisesRegex(ValueError, 'unreviewed gzip scratch placement'):
            mod.verify_fit(fixture(image_payload=compressed, compression='gzip'),
                           unreviewed, self.libfdt)

    def test_gzip_without_spl_support_rejected(self):
        compressed = gzip.compress(b'X' * 256)
        disabled = CONFIG.replace('CONFIG_SPL_GZIP=y', '# CONFIG_SPL_GZIP is not set')
        with self.assertRaisesRegex(ValueError, 'gzip is disabled'):
            mod.verify_fit(fixture(image_payload=compressed, compression='gzip'),
                           disabled, self.libfdt)

    def test_corrupt_gzip_with_matching_fit_hash_rejected(self):
        compressed = gzip.compress(b'X' * 256)[:-2]
        with self.assertRaisesRegex(ValueError, 'incomplete or trailing gzip'):
            self.verify(fixture(image_payload=compressed, compression='gzip'))

    def test_unknown_compression_rejected(self):
        with self.assertRaisesRegex(ValueError, 'unsupported FIT image compression'):
            self.verify(fixture(compression='lzma'))

    def test_explicit_none_compression_accepted(self):
        result = self.verify(fixture(compression='none'))
        self.assertEqual(result['memory']['gzip_images_decompressed_and_bounded'], 0)

    def test_sha256_supported_with_explicit_config(self):
        import hashlib
        value = hashlib.sha256(PAYLOAD).digest()
        config = CONFIG + '\nCONFIG_SPL_SHA256=y\n'
        result = mod.verify_fit(fixture(hash_algo='sha256', hash_value=value),
                                config, self.libfdt)
        self.assertEqual(result['algorithms'], ['sha256'])

    def test_crc32_disabled_rejected(self):
        config = CONFIG.replace('CONFIG_SPL_CRC32=y', '# CONFIG_SPL_CRC32 is not set')
        with self.assertRaisesRegex(ValueError, 'CRC32 cannot be verified'):
            mod.verify_fit(fixture(), config, self.libfdt)

    def test_fit_staging_limit_rejected(self):
        with self.assertRaisesRegex(ValueError, '16 MiB staging budget'):
            self.verify(fixture() + b'\x00' * (0x1000000 + 1))

    def test_unknown_algo_rejected(self):
        with self.assertRaisesRegex(ValueError, 'unknown or unsupported'):
            self.verify(fixture(hash_algo='md5'))

    def test_invalid_truncated_fdt_rejected(self):
        with self.assertRaisesRegex(ValueError, 'FIT totalsize outside file'):
            self.verify(fixture(malformed=True))

    def test_load_past_64m_rejected(self):
        with self.assertRaisesRegex(ValueError, '64 MiB'):
            self.verify(fixture(load=0x43fffff0, entry=0x43fffff0))

    def test_load_inside_staging_rejected(self):
        with self.assertRaisesRegex(ValueError, 'staged FIT'):
            self.verify(fixture(load=0x41000000, entry=0x41000000))

    def test_active_spl_bss_collision_rejected(self):
        with self.assertRaisesRegex(ValueError, 'SPL BSS'):
            self.verify(fixture(load=0x43e00000, entry=0x43e00000))

    def test_spl_stack_pointer_collision_rejected(self):
        with self.assertRaisesRegex(ValueError, 'SPL stack pointer'):
            self.verify(fixture(load=mod.SPL_STACK_POINTER, entry=mod.SPL_STACK_POINTER))

    def test_top_of_ram_cma_is_hypothesis_not_veto(self):
        result = self.verify(fixture(load=0x43000000, entry=0x43000000))
        self.assertEqual(result['memory']['overlap_with_hypothetical_top_16m_cma'], 1)
        self.assertFalse(result['memory']['actual_cma_placement_verified'])
        self.assertFalse(result['memory']['spl_stack_extent_verified'])

    def test_default_configuration_refs_checked(self):
        result = self.verify(fixture())
        self.assertEqual(result['configuration']['default_configuration_refs_checked'], 1)
        self.assertTrue(result['configuration']['default_configuration_is_only_runtime_candidate'])

    def test_missing_default_configuration_rejected(self):
        with self.assertRaisesRegex(ValueError, 'default configuration does not exist'):
            self.verify(fixture(default_name='conf-bad'))

    def test_unresolved_default_image_ref_rejected(self):
        with self.assertRaisesRegex(ValueError, 'references missing image'):
            self.verify(fixture(reference='not-in-images'))

    def test_missing_default_description_rejected(self):
        with self.assertRaisesRegex(ValueError, 'FIT configuration description'):
            self.verify(fixture(conf_description=None))

    def test_missing_alternate_description_rejected(self):
        with self.assertRaisesRegex(ValueError, 'FIT configuration description'):
            self.verify(fixture(extra_config_reference='kernel-1',
                                extra_config_description=None))

    def test_alternate_invalid_image_reference_rejected(self):
        with self.assertRaisesRegex(ValueError, 'references missing image'):
            self.verify(fixture(extra_config_reference='ghost-image'))

    def test_valid_alternate_checked_even_when_not_default(self):
        result = self.verify(fixture(extra_config_reference='kernel-1'))
        self.assertEqual(result['configuration']['configurations_checked'], 2)
        self.assertEqual(result['configuration']['all_configuration_refs_checked'], 2)
        self.assertFalse(result['configuration']['default_configuration_is_only_runtime_candidate'])
        self.assertFalse(result['configuration']['runtime_selected_configuration_verified'])

    def test_kernel_only_config_requires_spl_os_boot(self):
        disabled = CONFIG.replace('CONFIG_SPL_OS_BOOT=y',
                                  '# CONFIG_SPL_OS_BOOT is not set')
        with self.assertRaisesRegex(ValueError, 'no bootable firmware/kernel'):
            mod.verify_fit(fixture(), disabled, self.libfdt)
        firmware = fixture(include_kernel_ref=False, firmware_ref='kernel-1')
        self.assertEqual(mod.verify_fit(firmware, disabled, self.libfdt)['hash_count'], 1)

    def test_no_bootable_image_ref_rejected(self):
        with self.assertRaisesRegex(ValueError, 'no bootable firmware/kernel'):
            self.verify(fixture(include_kernel_ref=False))

    def test_bad_entry_rejected(self):
        with self.assertRaisesRegex(ValueError, 'entry outside'):
            self.verify(fixture(entry=0x40000000))

    def test_unsupported_digest_length_rejected(self):
        with self.assertRaisesRegex(ValueError, 'payload hash mismatch'):
            self.verify(fixture(hash_value=b'\x00' * 32))


if __name__ == '__main__':
    unittest.main()
