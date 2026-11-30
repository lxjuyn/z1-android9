"""Offline rejection and mapping tests; no device, modem, or private blob needed."""
import importlib.util
from pathlib import Path
import struct
import sys
import unittest

DIAG = Path(__file__).resolve().parents[1] / 'scripts' / 'diag'
sys.path.insert(0, str(DIAG))
spec = importlib.util.spec_from_file_location('md1_contract', DIAG / 'z1_md1_contract.py')
md = importlib.util.module_from_spec(spec)
spec.loader.exec_module(md)


def firmware():
    header = bytearray(188)
    header[:12] = b'CHECK_HEADER'
    struct.pack_into('<3I', header, 12, 2, 2, 1)
    header[24:34] = b'MT6572_S00'
    header[168] = 1
    struct.pack_into('<4I', header, 172, 8 * md.MIB, 512, 0, 188)
    return bytearray(512 + 228) + header


def layout(**overrides):
    # Synthetic address only; deliberately not a proposed Z1 runtime placement.
    arguments = dict(base=0x90000000, md_size=8 * md.MIB, smem_size=2 * md.MIB,
                     required=8 * md.MIB, ram_start=0x80000000, ram_size=0x40000000)
    arguments.update(overrides)
    return md.candidate_layout(**arguments)


class FirmwareTests(unittest.TestCase):
    def test_valid_with_vendor_padding(self):
        result = md.inspect_firmware(firmware())
        self.assertEqual(result['padding_before_header_bytes'], 228)
        self.assertEqual(result['required_memory_bytes'], 8 * md.MIB)
        self.assertIsNone(result['runtime_reserved_bytes'])
        self.assertFalse(result['signature_verified'])
        self.assertFalse(result['ready_to_start_modem'])

    def test_truncated_or_header_only(self):
        for data in (b'', b'CHECK_HEADER', firmware()[-188:], firmware()[:-1]):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                md.inspect_firmware(data)

    def test_rejects_interior_header_and_trailing_data(self):
        with self.assertRaises(ValueError):
            md.inspect_firmware(firmware() + b'UNTRUSTED_TRAILER')

    def test_incompatible_and_inconsistent_fields(self):
        for offset, value in [(12, 1), (12, 3), (16, 0), (20, 2), (172, 0),
                              (172, 256), (176, 0), (176, 1024), (184, 192)]:
            data = firmware()
            struct.pack_into('<I', data, len(data) - 188 + offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                md.inspect_firmware(data)

    def test_wrong_soc_or_modem_binding(self):
        for offset, value in [(24, ord('X')), (168, 2)]:
            data = firmware()
            data[-188 + offset] = value
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                md.inspect_firmware(data)

    def test_opaque_reserved_info_is_not_interpreted_as_memory(self):
        data = firmware()
        struct.pack_into('<I', data, len(data) - 8, 0x7C0000)
        result = md.inspect_firmware(data)
        self.assertEqual(result['reserved_info_opaque'], 0x7C0000)
        self.assertEqual(result['required_memory_bytes'], 8 * md.MIB)


class LayoutTests(unittest.TestCase):
    def test_eight_mib_requirement_does_not_include_shared_memory(self):
        result = layout()
        self.assertEqual(result['reserved_end_exclusive'], 0x90A00000)
        self.assertEqual(result['md_smem_address'], 0x40800000)
        self.assertEqual(result['ap_bank4_words'], [0x4F4F4F91, 0x4F4F4F4F])
        self.assertEqual(result['md_bank4_words'], [0x4F4F4F11, 0x4F4F4F4F])
        self.assertFalse(result['ready_to_start_modem'])

    def test_fallback_22_mib_remaps_same_32_mib_window(self):
        result = layout(md_size=22 * md.MIB)
        self.assertEqual(result['md_smem_address'], 0x41600000)
        self.assertEqual(result['reserved_end_exclusive'], 0x91800000)
        self.assertEqual(result['md_bank4_words'], result['md_bank0_words'])
        self.assertFalse(result['ready_to_start_modem'])

    def test_bad_alignment(self):
        for args in [dict(base=0x91000000), dict(md_size=9 * md.MIB),
                     dict(smem_size=3 * md.MIB)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                layout(**args)

    def test_missing_small_or_oversize_allocations(self):
        for args in [dict(required=0), dict(md_size=6 * md.MIB), dict(smem_size=0),
                     dict(md_size=32 * md.MIB), dict(smem_size=26 * md.MIB)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                layout(**args)

    def test_overflow_and_outside_ram(self):
        for args in [dict(base=-1), dict(base=0x100000000), dict(base=0x7E000000),
                     dict(ram_size=0), dict(ram_size=0x90000000),
                     dict(base=0xC0000000), dict(base=True)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                layout(**args)

    def test_overlap_at_start_middle_and_end(self):
        for occupied in [[(0x8FE00000, 4 * md.MIB)], [(0x90200000, 2 * md.MIB)],
                         [(0x909FFFFF, 1)], [(0x80000000, 0x40000000)]]:
            with self.subTest(occupied=occupied), self.assertRaises(ValueError):
                layout(occupied=occupied)

    def test_adjacent_regions_are_not_overlaps(self):
        result = layout(occupied=[(0x8FE00000, 2 * md.MIB), (0x90A00000, md.MIB)])
        self.assertFalse(result['ready_to_start_modem'])

    def test_malformed_occupied_ranges(self):
        for occupied in [[(-1, 1)], [(0, 0)], [(0xFFFFFFFF, 2)], [(False, 1)],
                         None, {}, [1], [[0]], [[0, 1, 2]]]:
            with self.subTest(occupied=occupied), self.assertRaises(ValueError):
                layout(occupied=occupied)


class KernelTests(unittest.TestCase):
    def test_unknown_image_rejected_before_offset_interpretation(self):
        with self.assertRaisesRegex(ValueError, 'SHA256'):
            md.inspect_kernel(b'not the Z1 stock kernel')


if __name__ == '__main__':
    unittest.main()
