#!/usr/bin/env python3
"""Inspect Z1 MD1 firmware/resources and calculate offline memory candidates.

This tool only reads local files. Its output never authorizes modem startup.
The stock kernel must match z1_stock_ccci_symbols.STOCK_SHA256 before its fixed
ARM instruction/data locations may be interpreted. See the companion document
for the pinned MT6572 BSP source and the meaning of each evidence address.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from z1_stock_ccci_symbols import STOCK_SHA256, STOCK_VMA, read_symbols

MIB = 1024 * 1024
HEADER_SIZE = 188
EMI_BASE = 0x80000000
WINDOW = 32 * MIB
SIZE_ALIGNMENT = 2 * MIB
STOCK_SMEM_USED = 0x1C4000


def inspect_firmware(data):
    """Strictly inspect an unencrypted v2 Z1 MD1 2G firmware trailer.

    This is a structural check, not signature verification. The vendor loader
    tolerates some older/missing headers; this offline tool intentionally does
    not, because such inputs cannot establish the contract used here.
    """
    if len(data) <= HEADER_SIZE:
        raise ValueError('firmware is truncated or has no payload')
    header = data[-HEADER_SIZE:]
    if header[:12] != b'CHECK_HEADER':
        raise ValueError('missing terminal CHECK_HEADER v2 trailer')
    version, product, image_type = struct.unpack_from('<3I', header, 12)
    required, image_size, reserved, header_size = struct.unpack_from('<4I', header, 172)
    if version != 2 or header_size != HEADER_SIZE:
        raise ValueError('unsupported header version or declared size')
    if product not in (1, 2) or image_type != 1 or header[168] != 1:
        raise ValueError('expected debug/release 2G firmware bound to MD1')
    if header[24:40].split(b'\0', 1)[0] != b'MT6572_S00':
        raise ValueError('firmware platform is not MT6572_S00')
    if required == 0 or image_size == 0:
        raise ValueError('zero memory requirement or payload size is unproven')
    if image_size > len(data) - HEADER_SIZE or image_size > required:
        raise ValueError('declared image exceeds available payload or required memory')
    return {
        'file_sha256': hashlib.sha256(data).hexdigest(),
        'file_bytes': len(data), 'header_version': version,
        'header_bytes': header_size, 'product_version': product,
        'image_type': image_type, 'platform': 'MT6572_S00', 'bind_sys_id': 1,
        'required_memory_bytes': required, 'image_bytes': image_size,
        'padding_before_header_bytes': len(data) - HEADER_SIZE - image_size,
        'ext_attr': header[169], 'reserved_info_opaque': reserved,
        'signature_verified': False, 'runtime_reserved_base': None,
        'runtime_reserved_bytes': None, 'ready_to_start_modem': False,
    }


def candidate_layout(base, md_size, smem_size, required, ram_start, ram_size,
                     occupied=()):
    """Compute, never install, the single-window mapping seen in stock Z1.

    occupied is a list/tuple of (base, size) physical ranges from a caller's
    independent memory inventory. Passing it does not prove that it is complete.
    No example address or fallback size is presented as observed board state.
    """
    values = (base, md_size, smem_size, required, ram_start, ram_size)
    if any(type(value) is not int or value < 0 or value > 0xFFFFFFFF
           for value in values):
        raise ValueError('addresses/sizes must be unsigned 32-bit integers')
    if base % WINDOW or md_size % SIZE_ALIGNMENT or smem_size % SIZE_ALIGNMENT:
        raise ValueError('base must align to 32 MiB and sizes to 2 MiB')
    if required == 0 or md_size < required:
        raise ValueError('MD reservation is smaller than firmware requirement')
    if smem_size < STOCK_SMEM_USED:
        raise ValueError('SMEM is smaller than the stock 0x1c4000-byte layout')
    end = base + md_size + smem_size
    if ram_size == 0 or ram_start + ram_size > 0x100000000 or end > 0x100000000:
        raise ValueError('physical range overflows the 32-bit address space')
    if base < max(ram_start, EMI_BASE) or end > ram_start + ram_size:
        raise ValueError('candidate lies outside supplied AP DRAM')
    if md_size + smem_size > WINDOW:
        raise ValueError('candidate needs more than the one mapped 32 MiB bank slot')
    if not isinstance(occupied, (list, tuple)):
        raise ValueError('occupied ranges must be a list of [base, size] pairs')
    for entry in occupied:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise ValueError('each occupied range must be a [base, size] pair')
        start, size = entry
        if type(start) is not int or type(size) is not int or start < 0 or size <= 0:
            raise ValueError('occupied ranges require nonnegative base and positive size')
        if start + size > 0x100000000:
            raise ValueError('occupied range overflows the 32-bit address space')
        if base < start + size and start < end:
            raise ValueError('candidate overlaps an occupied physical range')
    smem = base + md_size
    ap_word0 = 0x4F4F4F00 | ((smem >> 24) | 1)
    md_word0 = 0x4F4F4F00 | (((smem - EMI_BASE) >> 24) | 1)
    rom_word0 = 0x4F4F4F00 | (((base - EMI_BASE) >> 24) | 1)
    return {
        'kind': 'offline_candidate_not_observed_board_state',
        'md_base': base, 'md_bytes': md_size, 'smem_base': smem,
        'smem_bytes': smem_size, 'reserved_end_exclusive': end,
        'md_smem_address': 0x40000000 + md_size,
        'ap_bank4_words': [ap_word0, 0x4F4F4F4F],
        'md_bank4_words': [md_word0, 0x4F4F4F4F],
        'md_bank0_words': [rom_word0, 0x4F4F4F4F],
        'ready_to_start_modem': False,
        'still_required': ['observed DFO and reservation base/size',
                           'complete live AP reserved-memory overlap audit',
                           'EMI MPU, power/clock/reset integration',
                           'CCCI shared-memory protocol and firmware authentication'],
    }


def inspect_kernel(data):
    digest = hashlib.sha256(data).hexdigest()
    if digest != STOCK_SHA256:
        raise ValueError('unknown stock kernel SHA256; fixed evidence offsets are unsafe')
    symbols = dict(read_symbols(data))

    def word(address):
        return struct.unpack_from('<I', data, address - STOCK_VMA)[0]

    def expect(address, instruction):
        if word(address) != instruction:
            raise ValueError(f'instruction mismatch at {address:#x}')

    def mov16(address, register, top=False):
        instruction = word(address)
        opcode = 0xE3400000 if top else 0xE3000000
        if instruction & 0xFFF0F000 != opcode | register << 12:
            raise ValueError(f'expected ARM movw/movt at {address:#x}')
        return (instruction & 0xFFF) | ((instruction >> 4) & 0xF000)

    def pair(lo, hi, register):
        return mov16(lo, register) | mov16(hi, register, True) << 16

    mappings = [struct.unpack_from('<4I', data, addr - STOCK_VMA)
                for addr in range(0xC09380F0, 0xC0938170, 16)]

    def phys(virtual):
        for start, pfn, size, _ in mappings:
            if start <= virtual < start + size:
                return (pfn << 12) + virtual - start
        raise ValueError(f'unmapped stock virtual address {virtual:#x}')

    # ccci_mach_init assigns these two virtual bases to globals consumed by remap.
    expect(0xC09266FC, 0xE3A05A01)  # mov r5,#0x1000
    infra = 0x1000 | mov16(0xC0926704, 5, True) << 16
    expect(0xC0926724, 0xE3A04000)  # mov r4,#0
    mcu = mov16(0xC0926728, 4, True) << 16
    expect(0xC0926748, 0xE58C5470)
    expect(0xC092674C, 0xE58C4474)
    for addr, opcode in [(0xC0546B58, 0xE58EC300), (0xC0546B70, 0xE58E2304),
                         (0xC0546AC0, 0xE58EC308), (0xC0546AD8, 0xE58E230C),
                         (0xC0546A3C, 0xE5836200), (0xC0546A54, 0xE5823204)]:
        expect(addr, opcode)
    filler = pair(0xC0546AA8, 0xC0546AAC, 12)
    if filler != 0x4F4F4F01 or pair(0xC0546B40, 0xC0546B44, 12) != filler:
        raise ValueError('unexpected stock remap encoding')
    # md_init maps boot-slave registers; let_md_go writes their keys in order.
    expect(0xC0546CF0, 0xE3A00000)
    vector = mov16(0xC0546CF4, 0, True) << 16
    key = pair(0xC0546D14, 0xC0546D18, 0)
    enable = pair(0xC0546D2C, 0xC0546D30, 0)
    key_value = pair(0xC0546138, 0xC054613C, 3)
    enable_value = pair(0xC0546160, 0xC0546164, 3)
    expect(0xC0546D44, 0xE3A00000)
    watchdog = mov16(0xC0546D48, 0, True) << 16
    expect(0xC0546D78, 0xE3A00098)  # GIC INTID 152, hence SPI 120
    expect(0xC0546FEC, 0x03A0C971)  # MD1 calculated SMEM usage 0x1c4000
    expect(0xC003CA28, 0xE3A02616)  # fallback MD 22 MiB
    expect(0xC003CA2C, 0xE3A03602)  # fallback shared 2 MiB
    sys_md1 = struct.unpack_from('<13I', data, 0xC095FC24 - STOCK_VMA)
    ops = struct.unpack_from('<2I', data, sys_md1[10] - STOCK_VMA)
    if ops != (symbols['general_sys_enable_op'], symbols['general_sys_disable_op']):
        raise ValueError('unexpected stock SYS_MD1 power operations')
    return {
        'kernel_sha256': digest, 'ready_to_start_modem': False,
        'ap_ccif_physical': phys(0xF000C000), 'ap_ccif_gic_spi': 75,
        'md_watchdog_physical': watchdog, 'md_watchdog_gic_spi': 120,
        'remap': {'infra_physical': phys(infra), 'mcu_physical': phys(mcu),
                  'md_bank0_registers': [phys(infra) + 0x300, phys(infra) + 0x304],
                  'md_bank4_registers': [phys(infra) + 0x308, phys(infra) + 0x30C],
                  'ap_bank4_registers': [phys(mcu) + 0x200, phys(mcu) + 0x204],
                  'invalid_address': 0x4E000000, 'slot_bytes': WINDOW},
        'boot_slave': {'vector': vector, 'key': key, 'enable': enable,
                       'key_value': key_value, 'vector_value': 0,
                       'enable_value': enable_value,
                       'wdt_disable_value': mov16(0xC0546114, 2)},
        'power': {'control_register': phys(sys_md1[6]),
                  'status_mask': sys_md1[5], 'sram_power_down_mask': sys_md1[7],
                  'sram_ack_mask': sys_md1[8], 'bus_protection_mask': sys_md1[9],
                  'operation': 'spm_mtcmos_ctrl_general_locked'},
        'memory': {'firmware_requirement_is_not_reservation': True,
                   'allocation_base_alignment': WINDOW,
                   'allocation_size_alignment': SIZE_ALIGNMENT,
                   'fallback_md_bytes': 22 * MIB, 'fallback_smem_bytes': 2 * MIB,
                   'stock_smem_used_bytes': STOCK_SMEM_USED,
                   'runtime_reserved_base': None, 'runtime_reserved_bytes': None},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('firmware').add_argument('path', type=Path)
    commands.add_parser('kernel').add_argument('path', type=Path)
    layout = commands.add_parser('layout', help='hypothetical arithmetic, no device writes')
    for name in ('base', 'md-size', 'smem-size', 'required', 'ram-start', 'ram-size'):
        layout.add_argument('--' + name, type=lambda value: int(value, 0), required=True)
    layout.add_argument('--occupied', type=Path,
                        help='JSON list of [physical base, bytes] occupied ranges')
    args = parser.parse_args()
    try:
        if args.command == 'firmware':
            result = inspect_firmware(args.path.read_bytes())
        elif args.command == 'kernel':
            result = inspect_kernel(args.path.read_bytes())
        else:
            occupied = json.loads(args.occupied.read_text()) if args.occupied else ()
            result = candidate_layout(args.base, args.md_size, args.smem_size, args.required,
                                      args.ram_start, args.ram_size, occupied)
    except (ValueError, OSError, struct.error) as error:
        parser.exit(2, f'error: {error}\n')
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
