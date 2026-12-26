"""GFX100S 2.13 V34 扩展构建通用工具（地址校验、分配器、V34 解包与 LUT 校验）。"""

from __future__ import annotations

import json
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Tuple

from .arm_asm import encode_branch

REPO_ROOT = Path(__file__).resolve().parents[3]


class BumpAllocator:
    """在已验证为零的连续 RAM 空间内按对齐要求顺序分配。"""

    def __init__(self, start: int, limit: int, ram: bytearray):
        self.cursor = start
        self.limit = limit
        self.ram = ram

    def align(self, alignment: int = 4) -> int:
        rem = self.cursor % alignment
        if rem:
            self.cursor += alignment - rem
        return self.cursor

    def write(self, data: bytes, alignment: int = 4) -> int:
        addr = self.align(alignment)
        end = addr + len(data)
        if end > self.limit:
            raise OverflowError(f"Allocator overflow: 0x{end:08x} > 0x{self.limit:08x}")
        if any(self.ram[addr:end]):
            raise RuntimeError(f"Target RAM 0x{addr:08x}..0x{end:08x} is not zero!")
        self.ram[addr:end] = data
        self.cursor = end
        return addr


def expect_u32(ram: bytearray, addr: int, expected: int, desc: str) -> None:
    actual = struct.unpack_from("<I", ram, addr)[0]
    if actual != expected:
        raise ValueError(
            f"Fail-closed mismatch at 0x{addr:08x} ({desc}): expected 0x{expected:08x}, got 0x{actual:08x}"
        )


def patch_u32(ram: bytearray, addr: int, expected: int, new_val: int, desc: str) -> None:
    expect_u32(ram, addr, expected, desc)
    struct.pack_into("<I", ram, addr, new_val)


def patch_branch(ram: bytearray, site: int, expected_target: int, new_target: int, desc: str) -> None:
    exp_word = encode_branch(site, expected_target)
    new_word = encode_branch(site, new_target)
    patch_u32(ram, site, exp_word, new_word, desc)


def unpack_v34(zip_path: Path, repo_root: Path | None = None) -> Tuple[bytearray, bytearray, int]:
    """将 v34 ZIP 包还原为 (init_bytes, ram_bytes, stage_cfg_offset)。"""
    root = repo_root or REPO_ROOT
    with zipfile.ZipFile(zip_path) as zf:
        init_bytes = bytearray(zf.read("FFINIT.BIN"))
        boot_bytes = zf.read("FFBOOT.BIN")

    fast_layout = json.loads(
        (root / "third_party/fujimod/sd-boot-v1-xp4-sd-card-fast-read.generated.json").read_text("utf-8")
    )
    cfg_off = 0x2000 + fast_layout["symbols"]["sd_card_fast_read_config"] + 20
    stage_addr, stage_hdr, stage_recs, stage_size = struct.unpack_from("<4I", init_bytes, cfg_off)

    # 校验 FFBOOT.BIN 长度与 CRC32 是否与 FFINIT.BIN 头部一致
    hdr_len, hdr_crc = struct.unpack_from("<2I", init_bytes, 0x4000 + 1920 + 4)
    if hdr_len != len(boot_bytes) or hdr_crc != zlib.crc32(boot_bytes):
        raise ValueError("Input V34 FFBOOT.BIN failed CRC32/length check against FFINIT.BIN")

    stage = boot_bytes[stage_addr : stage_addr + stage_size]
    _, _, _, _, patch_at, patch_val, n_copies, n_zeros = struct.unpack_from("<8I", stage, stage_hdr)
    copies = [struct.unpack_from("<3I", stage, stage_recs + i * 12) for i in range(n_copies)]
    z_off = stage_recs + n_copies * 12
    zeros = [struct.unpack_from("<2I", stage, z_off + i * 8) for i in range(n_zeros)]

    max_end = max([len(boot_bytes)] + [d + s for d, _, s in copies] + [d + s for d, s in zeros])
    ram = bytearray(max_end)
    ram[: len(boot_bytes)] = boot_bytes
    for dst, src, sz in copies:
        ram[dst : dst + sz] = ram[src : src + sz]
    for dst, sz in zeros:
        ram[dst : dst + sz] = b"\x00" * sz
    ram[stage_addr : stage_addr + stage_size] = b"\x00" * stage_size
    struct.pack_into("<I", ram, patch_at, patch_val)
    return init_bytes, ram, cfg_off


def validate_lut_binary(lut_bytes: bytes) -> None:
    """校验 32 KiB 16x16x16 12-bit 硬件 LUT 格式及灰阶中性轴零偏色。"""
    if len(lut_bytes) != 32768:
        raise ValueError(f"Expected 32768-byte LUT, got {len(lut_bytes)}")
    vals = struct.unpack("<16384H", lut_bytes)
    for idx in range(4096):
        r, g, b, pad = vals[idx * 4 : idx * 4 + 4]
        if pad != 0:
            raise ValueError(f"Non-zero pad at LUT index {idx}: {pad}")
        if max(r, g, b) > 4095:
            raise ValueError(f"LUT value > 4095 at index {idx}: {(r, g, b)}")
    for k in range(16):
        idx = k * 256 + k * 16 + k
        r, g, b, _ = vals[idx * 4 : idx * 4 + 4]
        if not (r == g == b):
            raise ValueError(f"Neutral axis mismatch at k={k}: {(r, g, b)}")
