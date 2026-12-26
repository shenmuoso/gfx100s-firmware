"""Comprehensive Unicorn ARMv7 + structural verification suite for V34 + HS Pure + LC Leica Oil."""

from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
    from unicorn.arm_const import (
        UC_ARM_REG_CPSR,
        UC_ARM_REG_FP,
        UC_ARM_REG_IP,
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_R3,
        UC_ARM_REG_R4,
        UC_ARM_REG_R5,
        UC_ARM_REG_R6,
        UC_ARM_REG_R7,
        UC_ARM_REG_R8,
        UC_ARM_REG_R9,
        UC_ARM_REG_R10,
        UC_ARM_REG_SP,
    )
except ImportError:  # pragma: no cover - optional dependency for ARMv7 emulation
    Uc = None

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from film_simulations.hs_lc import builder as bhl  # noqa: E402
from film_simulations.hs_lc.artwork import build_all_hs_gvff, build_all_lc_gvff  # noqa: E402

HS_LUT_PATH = REPO_ROOT / "assets/film_simulations/hs_hncs_pure_16x16x16.bin"
LC_LUT_PATH = REPO_ROOT / "assets/film_simulations/lc_leica_oil_16x16x16.bin"
RELEASE_ZIP = REPO_ROOT / "firmware/gfx100s-2.13-full-v34-hs-lc.zip"
RELEASE_MANIFEST = REPO_ROOT / "docs/v34-hs-lc-manifest.json"


def parse_gvff_subpaths(blob: bytes):
    assert blob[:4] == b"GVFF"
    paths, paints = struct.unpack_from("<2I", blob, 20)
    off = 56 + paints * 36
    fill_subpaths = []
    for _ in range(paths):
        mode = struct.unpack_from("<I", blob, off)[0]
        count, size = struct.unpack_from("<2I", blob, off + 44)
        cmds = blob[off + 52 : off + 52 + count]
        start = off + 56 + (count // 4) * 4
        coords = struct.unpack_from(f"<{size // 4}f", blob, start)
        off = start + size
        if mode != 2:
            continue
        cur, ci = [], 0
        for cmd in cmds:
            op = cmd & 0xFE
            if op == 0x00:
                if cur:
                    fill_subpaths.append(cur)
                    cur = []
            elif op == 0x02:
                if cur:
                    fill_subpaths.append(cur)
                cur = [(coords[ci], coords[ci + 1])]
                ci += 2
            elif op == 0x04:
                cur.append((coords[ci], coords[ci + 1]))
                ci += 2
            elif op == 0x0A:
                ci += 4
            elif op == 0x0C:
                ci += 6
        if cur:
            fill_subpaths.append(cur)
    return fill_subpaths


def winding_number(pt: tuple[float, float], poly: list[tuple[float, float]]) -> int:
    """Dan Sunday exact non-zero winding number test (mirrors real OpenVG VG_NON_ZERO GPU rule)."""
    px, py = pt
    wn = 0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if y1 <= py:
            if y2 > py and ((x2 - x1) * (py - y1) - (px - x1) * (y2 - y1)) > 0:
                wn += 1
        else:
            if y2 <= py and ((x2 - x1) * (py - y1) - (px - x1) * (y2 - y1)) < 0:
                wn -= 1
    return wn


def total_winding(pt: tuple[float, float], polys: list[list[tuple[float, float]]]) -> int:
    return sum(winding_number(pt, poly) for poly in polys)


@unittest.skipIf(Uc is None, "需要安装 unicorn 以运行 ARMv7 模拟测试")
class TestV34HsLcFirmware(unittest.TestCase):
    ram: bytes
    v34_ram: bytes
    init_bytes: bytes
    boot_bytes: bytes
    manifest: dict
    mu: Uc

    _tmpdir: tempfile.TemporaryDirectory[str] | None = None
    zip_path: Path

    @classmethod
    def setUpClass(cls) -> None:
        if RELEASE_ZIP.exists() and RELEASE_MANIFEST.exists():
            cls.zip_path = RELEASE_ZIP
            cls.manifest = json.loads(RELEASE_MANIFEST.read_text("utf-8"))
            with zipfile.ZipFile(cls.zip_path) as zf:
                cls.init_bytes = zf.read("FFINIT.BIN")
                cls.boot_bytes = zf.read("FFBOOT.BIN")
        else:
            cls._tmpdir = tempfile.TemporaryDirectory()
            tmp = Path(cls._tmpdir.name)
            cls.manifest = bhl.build_v34_hs_lc(out_dir=tmp, write_preview=False)
            cls.zip_path = tmp / "gfx100s-2.13-full-v34-hs-lc.zip"
            cls.init_bytes = (tmp / "FFINIT.BIN").read_bytes()
            cls.boot_bytes = (tmp / "FFBOOT.BIN").read_bytes()
        _, ram_ba, _ = bhl.unpack_v34(cls.zip_path)
        cls.ram = bytes(ram_ba)
        _, v34_ba, _ = bhl.unpack_v34(REPO_ROOT / "firmware/gfx100s-2.13-full-v34.zip")
        cls.v34_ram = bytes(v34_ba)

        mu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        ram_aligned = (len(cls.ram) + 0xFFFFF) & ~0xFFFFF
        mu.mem_map(0x00000000, ram_aligned)
        mu.mem_write(0x00000000, cls.ram)
        mu.mem_map(0x0A000000, 0x00200000)
        cls.mu = mu

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._tmpdir is not None:
            cls._tmpdir.cleanup()

        mu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        ram_aligned = (len(cls.ram) + 0xFFFFF) & ~0xFFFFF
        mu.mem_map(0x00000000, ram_aligned)
        mu.mem_write(0x00000000, cls.ram)
        mu.mem_map(0x0A000000, 0x00200000)
        cls.mu = mu

    def _reset_regs(self) -> None:
        mu = self.mu
        mu.reg_write(UC_ARM_REG_CPSR, 0x13)
        for r in (
            UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
            UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
            UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_IP,
        ):
            mu.reg_write(r, 0)
        mu.reg_write(UC_ARM_REG_SP, 0x0A100000)
        mu.reg_write(UC_ARM_REG_FP, 0x0A100400)
        mu.reg_write(UC_ARM_REG_LR, 0x0A1FFFF0)

    def _run(self, start: int, stop_addrs: set[int] | int, max_insns: int = 400) -> int:
        stops = {stop_addrs} if isinstance(stop_addrs, int) else set(stop_addrs)
        pc = start
        for _ in range(max_insns):
            if pc in stops:
                return pc
            self.mu.emu_start(pc, 0xFFFFFFFF, count=1)
            pc = self.mu.reg_read(UC_ARM_REG_PC)
        self.fail(f"Did not reach {sorted(hex(x) for x in stops)} from 0x{start:08x}; last PC=0x{pc:08x}")

    def test_01_package_crc_and_zip_integrity(self) -> None:
        hdr_len, hdr_crc = struct.unpack_from("<2I", self.init_bytes, 0x4000 + 1920 + 4)
        self.assertEqual(hdr_len, len(self.boot_bytes))
        self.assertEqual(hdr_crc, zlib.crc32(self.boot_bytes))
        with zipfile.ZipFile(self.zip_path) as zf:
            self.assertEqual(sorted(zf.namelist()), ["FFBOOT.BIN", "FFINIT.BIN"])
            self.assertEqual(zf.read("FFINIT.BIN"), self.init_bytes)
            self.assertEqual(zf.read("FFBOOT.BIN"), self.boot_bytes)
        self.assertEqual(len(self.ram), len(self.v34_ram))

    def test_02_protected_regions_untouched(self) -> None:
        self.assertEqual(self.ram[0x008A0000:0x008E0000], self.v34_ram[0x008A0000:0x008E0000])
        self.assertEqual(self.ram[0x04900000:0x04B30000], self.v34_ram[0x04900000:0x04B30000])
        self.assertEqual(self.ram[0x017F1C8C:0x01811C8C], self.v34_ram[0x017F1C8C:0x01811C8C])
        self.assertEqual(self.ram[0x00871000:0x00879000], self.v34_ram[0x00871000:0x00879000])
        self.assertEqual(self.ram[0x00000000:0x00040000], self.v34_ram[0x00000000:0x00040000])
        # Adjacent table 0x014E30B4 right after original 0x014E2F24 MUST be untouched
        self.assertEqual(self.ram[0x014E30B4:0x014E3124], self.v34_ram[0x014E30B4:0x014E3124])

    def test_03_both_luts_and_isp_count(self) -> None:
        self.assertEqual(self.ram[0x046B0000:0x046B8000], HS_LUT_PATH.read_bytes())
        self.assertEqual(self.ram[0x046B8000:0x046C0000], LC_LUT_PATH.read_bytes())
        self.assertEqual(struct.unpack_from("<I", self.ram, 0x01811C8C)[0], 7)

    def test_04_all_isp_tables_aliased_to_provia(self) -> None:
        # Both film_id=1 (LC) and film_id=15 (HS) must match Provia [0] in EEPROM tables
        for tbl_base in (0x028D2D70, 0x028D2CD0, 0x028D2D20, 0x026FE4B0, 0x026FE500):
            p0 = struct.unpack_from("<I", self.ram, tbl_base)[0]
            self.assertEqual(struct.unpack_from("<I", self.ram, tbl_base + 1 * 4)[0], p0)
            self.assertEqual(struct.unpack_from("<I", self.ram, tbl_base + 15 * 4)[0], p0)
        # LC film_id=1 must match Provia [0] in ALL remaining ISP tables
        for tbl_base in (0x026FB4DC, 0x026FD25C, 0x026FD20C, 0x026FD1BC, 0x028D5C2C):
            p0 = struct.unpack_from("<I", self.ram, tbl_base)[0]
            self.assertEqual(struct.unpack_from("<I", self.ram, tbl_base + 1 * 4)[0], p0)
        for tbl_base in (0x026FCBB4, 0x026FCD44):
            for r in range(5):
                p0 = struct.unpack_from("<I", self.ram, tbl_base + r * 80)[0]
                self.assertEqual(struct.unpack_from("<I", self.ram, tbl_base + r * 80 + 4)[0], p0)
        self.assertEqual(self.ram[0x026FEA04 + 1], self.ram[0x026FEA04 + 0])

    def test_05_emu_setting_translator_011569c0(self) -> None:
        # Execute real Fujifilm setting translator 0x011569c0 on BOTH 0x451 (map_3124) & 0x45C (map_2f24)!
        # Exact 0x011569c0 column indices: 0=row_idx(setting_val), 1=[+0x00](col0=val+1), 2=[+0x04](raw_uival), 3=[+0x08](mode), 4=[+0x0C](w3)
        cases = [
            # (setting_id, setting_val, expected_mode, expected_raw_uival, expected_w3)
            (0x451, 2,  2,  19, 0x14),  # RA
            (0x451, 4,  22, 20, 0x15),  # FC
            (0x451, 6,  23, 21, 0x16),  # HS
            (0x451, 25, 24, 22, 0x17),  # LC
            (0x45C, 2,  2,  19, 0x14),
            (0x45C, 4,  22, 20, 0x15),
            (0x45C, 6,  23, 21, 0x16),
            (0x45C, 25, 24, 22, 0x17),
        ]
        for sid, sval, exp_mode, exp_raw, exp_w3 in cases:
            # Forward: setting_val (col 0 = row idx) -> mode (col 3 = word[2])
            self._reset_regs()
            self.mu.reg_write(UC_ARM_REG_R0, sid)
            self.mu.reg_write(UC_ARM_REG_R1, sval)
            self.mu.reg_write(UC_ARM_REG_R2, 0)
            self.mu.reg_write(UC_ARM_REG_R3, 3)
            self._run(0x011569C0, 0x0A1FFFF0)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), exp_mode, f"sid=0x{sid:x} val={sval} -> mode")

            # Reverse: mode (col 3) -> setting_val (col 0 = row idx)
            self._reset_regs()
            self.mu.reg_write(UC_ARM_REG_R0, sid)
            self.mu.reg_write(UC_ARM_REG_R1, exp_mode)
            self.mu.reg_write(UC_ARM_REG_R2, 3)
            self.mu.reg_write(UC_ARM_REG_R3, 0)
            self._run(0x011569C0, 0x0A1FFFF0)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), sval, f"sid=0x{sid:x} mode={exp_mode} -> val")

            # setting_val (0) -> col0 (1) == sval + 1
            self._reset_regs()
            self.mu.reg_write(UC_ARM_REG_R0, sid)
            self.mu.reg_write(UC_ARM_REG_R1, sval)
            self.mu.reg_write(UC_ARM_REG_R2, 0)
            self.mu.reg_write(UC_ARM_REG_R3, 1)
            self._run(0x011569C0, 0x0A1FFFF0)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), sval + 1, f"sid=0x{sid:x} val={sval} -> col0")

            # Mode (3) -> RAW UI val (2)
            self._reset_regs()
            self.mu.reg_write(UC_ARM_REG_R0, sid)
            self.mu.reg_write(UC_ARM_REG_R1, exp_mode)
            self.mu.reg_write(UC_ARM_REG_R2, 3)
            self.mu.reg_write(UC_ARM_REG_R3, 2)
            self._run(0x011569C0, 0x0A1FFFF0)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), exp_raw, f"sid=0x{sid:x} mode={exp_mode} -> raw")

            # Mode (3) -> w3 (4)
            self._reset_regs()
            self.mu.reg_write(UC_ARM_REG_R0, sid)
            self.mu.reg_write(UC_ARM_REG_R1, exp_mode)
            self.mu.reg_write(UC_ARM_REG_R2, 3)
            self.mu.reg_write(UC_ARM_REG_R3, 4)
            self._run(0x011569C0, 0x0A1FFFF0)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), exp_w3, f"sid=0x{sid:x} mode={exp_mode} -> w3")

    def test_06_emu_mode_to_film_id_and_lut_pipeline(self) -> None:
        out_buf = 0x0A010000
        for mode, exp_id in [(0, 0), (2, 13), (22, 14), (23, 15), (24, 1), (3, 4), (14, 16)]:
            self._reset_regs()
            self.mu.mem_write(out_buf, b"\xFF")
            self.mu.reg_write(UC_ARM_REG_R0, out_buf)
            self.mu.reg_write(UC_ARM_REG_R1, mode)
            self._run(0x021A5598, 0x0A1FFFF0)
            self.assertEqual(self.mu.mem_read(out_buf, 1)[0], exp_id, f"mode={mode}")

        ctx = 0x0A020000
        for film_id, exp_slot in [(13, 3), (14, 4), (15, 5), (1, 6)]:
            self._reset_regs()
            buf = bytearray(0x200)
            buf[0x5A] = film_id
            buf[0x59] = 1
            buf[0x4B] = 0
            buf[0x142] = 0
            self.mu.mem_write(ctx, bytes(buf))
            self.mu.reg_write(UC_ARM_REG_R0, ctx)
            self._run(0x02198FC4, 0x0A1FFFF0)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), exp_slot)

        # Negative test: film_id=1 with 0x4b=1 falls through
        self._reset_regs()
        buf = bytearray(0x200)
        buf[0x5A] = 1
        buf[0x59] = 1
        buf[0x4B] = 1
        self.mu.mem_write(ctx, bytes(buf))
        self.mu.reg_write(UC_ARM_REG_R0, ctx)
        self.assertEqual(self._run(0x02198FC4, {0x02198FC8, 0x0A1FFFF0}), 0x02198FC8)

        # get_lut_count() == 7
        self._reset_regs()
        self._run(0x011D5E14, 0x0A1FFFF0)
        self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), 7)

        # get_lut_ptr
        out_ptr = 0x0A021000
        for slot, exp_ret, exp_addr in [
            (0, 1, 0x017F1C8C),
            (3, 1, 0x01809C8C),
            (4, 1, 0x00871000),
            (5, 1, 0x046B0000),
            (6, 1, 0x046B8000),
            (7, 0, None),
        ]:
            self._reset_regs()
            self.mu.mem_write(out_ptr, struct.pack("<I", 0xDEADBEEF))
            self.mu.reg_write(UC_ARM_REG_R0, out_ptr)
            self.mu.reg_write(UC_ARM_REG_R1, slot)
            self._run(0x011D5DD0, 0x0A1FFFF0)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), exp_ret)
            if exp_addr is not None:
                self.assertEqual(struct.unpack("<I", self.mu.mem_read(out_ptr, 4))[0], exp_addr)

        for slot, exp_stop in [(5, 0x021990DC), (6, 0x021990DC), (4, 0x021990DC), (1, 0x021990D4)]:
            self._reset_regs()
            self.mu.reg_write(UC_ARM_REG_R0, slot)
            self.assertEqual(self._run(0x021990D0, {0x021990D4, 0x021990DC}), exp_stop)

    def test_07_emu_exif_makernote_dispatch_and_raw_conv(self) -> None:
        buf4, buf5 = 0x0A030000, 0x0A031000
        for mode, exp_exif, exp_mn, exp_meta, exp_disp in [
            (22, 21, 0x0C00, 23, 18),
            (23, 22, 0x0D00, 24, 19),
            (24, 23, 0x0E00, 25, 20),
        ]:
            self._reset_regs()
            self.mu.mem_write(buf4, b"\x00" * 0x300)
            self.mu.reg_write(UC_ARM_REG_R3, mode)
            self.mu.reg_write(UC_ARM_REG_R4, buf4)
            self.assertEqual(self._run(0x02326404, {0x02326514, 0x02326408}), 0x02326514)
            self.assertEqual(struct.unpack("<I", self.mu.mem_read(buf4 + 0x21D, 4))[0], exp_exif)

            self._reset_regs()
            self.mu.reg_write(UC_ARM_REG_R3, exp_exif)
            self.assertEqual(self._run(0x0230A65C, {0x0230A7A8, 0x0230A660}), 0x0230A7A8)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), exp_mn)

            self._reset_regs()
            self.mu.mem_write(buf5, b"\x00" * 0x300)
            self.mu.mem_write(buf5 + 0x21D, struct.pack("<I", exp_exif))
            self.mu.mem_write(buf4, b"\x00" * 0x20)
            self.mu.reg_write(UC_ARM_REG_R5, buf5)
            self.mu.reg_write(UC_ARM_REG_R4, buf4)
            self.assertEqual(self._run(0x023277F4, {0x02327868, 0x023277F8}), 0x02327868)
            self.assertEqual(self.mu.mem_read(buf4 + 5, 1)[0], exp_meta)

            self._reset_regs()
            self.mu.mem_write(buf4, b"\x00" * 0x400)
            self.mu.reg_write(UC_ARM_REG_R0, buf4)
            self.mu.reg_write(UC_ARM_REG_R1, exp_mn)
            self._run(0x043390F0, 0x0A1FFFF0)
            self.assertEqual(self.mu.mem_read(buf4 + 0x3A9, 1)[0], exp_disp)

        # 4 mode dispatch bridges
        for site, reg, eq_tgt, miss_tgt in [
            (0x02309F68, UC_ARM_REG_R2, 0x0230A050, 0x02309F6C),
            (0x02309FDC, UC_ARM_REG_R3, 0x0230A1B4, 0x02309FE0),
            (0x022B11F4, UC_ARM_REG_R3, 0x022B131C, 0x022B11F8),
            (0x022B125C, UC_ARM_REG_R3, 0x022B12C0, 0x022B1260),
        ]:
            for mode in (23, 24):
                self._reset_regs()
                self.mu.reg_write(reg, mode)
                self.assertEqual(self._run(site, {eq_tgt, miss_tgt}), eq_tgt)
            self._reset_regs()
            self.mu.reg_write(reg, 99)
            self.assertEqual(self._run(site, {eq_tgt, miss_tgt}), miss_tgt)

        # RAW-conv round-trip (HS: 21 <-> byte 1 <-> mode 23; LC: 22 <-> byte 17 <-> mode 24)
        for uival, rbyte, mode in [(21, 1, 23), (22, 17, 24)]:
            self._reset_regs()
            self.mu.mem_write(0x01A45D44, b"\x00" * 0x40)
            self.mu.reg_write(UC_ARM_REG_R5, uival)
            self.assertEqual(self._run(0x0213F140, {0x0213F154, 0x0213F148}), 0x0213F154)
            self.assertEqual(self.mu.mem_read(0x01A45D44 + 9, 1)[0], rbyte)

            self._reset_regs()
            self.mu.reg_write(UC_ARM_REG_R4, 0x01A45D44)
            self.assertEqual(self._run(0x043621AC, {0x043621B4}), 0x043621B4)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R2), mode)

            self._reset_regs()
            self.mu.reg_write(UC_ARM_REG_R3, 0x01A45D44)
            self.assertEqual(self._run(0x0216F304, {0x0216B7AC, 0x0216F30C}), 0x0216B7AC)
            self.assertEqual(struct.unpack("<I", self.mu.mem_read(0x0A100400 - 0x28, 4))[0], uival)

    def test_08_emu_ui_strings_badges_banner_and_osd(self) -> None:
        # String heights (HS 0x200E..0x2012, LC 0x2015..0x2019 -> 36)
        for sid in (0x200E, 0x2011, 0x2012, 0x2015, 0x2018, 0x2019):
            self._reset_regs()
            self.mu.reg_write(UC_ARM_REG_R0, sid)
            self._run(0x03FD14B4, 0x0A1FFFF0)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), 36, f"height sid=0x{sid:x}")

        # String line-info hook
        lines_out, h_out = 0x0A040000, 0x0A040010
        for sid, exp_lines, exp_h in [
            (0x200E, 1, 36), (0x200F, 2, 36), (0x2011, 5, 36), (0x2013, 1, 48), (0x2014, 1, 48),
            (0x2015, 1, 36), (0x2016, 2, 36), (0x2018, 5, 36), (0x201A, 1, 48), (0x201B, 1, 48),
        ]:
            self._reset_regs()
            self.mu.mem_write(lines_out, b"\xFF")
            self.mu.mem_write(h_out, b"\xFF\xFF")
            self.mu.reg_write(UC_ARM_REG_R0, sid)
            self.mu.reg_write(UC_ARM_REG_R1, lines_out)
            self.mu.reg_write(UC_ARM_REG_R2, h_out)
            self._run(0x03FCBE58, 0x0A1FFFF0)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), 1)
            self.assertEqual(self.mu.mem_read(lines_out, 1)[0], exp_lines)
            self.assertEqual(struct.unpack("<H", self.mu.mem_read(h_out, 2))[0], exp_h)

        # Banner hook 0x00895000 (0x200E -> HS_GFX_BAN, 0x2015 -> LC_GFX_BAN)
        obj = 0x0A041000
        for sid, exp_ban in [(0x200E, bhl.HS_GFX_BAN), (0x2015, bhl.LC_GFX_BAN), (0x2007, 0xFF00200C)]:
            self._reset_regs()
            self.mu.mem_write(obj, b"\x00" * 0x80)
            self.mu.mem_write(obj + 4, struct.pack("<I", sid))
            self.mu.reg_write(UC_ARM_REG_R0, obj)
            self.assertEqual(self._run(0x00895000, {0x0089502C, 0x008950A8}), 0x0089502C)
            self.assertEqual(self.mu.reg_read(UC_ARM_REG_R3), exp_ban)

        # 7 Live-View OSD hooks (0x00879d00..0x0087a300 + 0x4c)
        syms = self.manifest["symbols"]
        for suffix, base in [
            ("0d00", 0x00879D00), ("0e00", 0x00879E00), ("0f00", 0x00879F00),
            ("1000", 0x0087A000), ("1100", 0x0087A100), ("1200", 0x0087A200),
            ("1300", 0x0087A300),
        ]:
            for sval, exp_sym in [(6, f"hs_widget_osd_{suffix}"), (25, f"lc_widget_osd_{suffix}")]:
                self._reset_regs()
                # Push matching frame expected by pop {r4, ip}; msr apsr_f, ip; pop {r0-r3, ip, lr}
                self.mu.mem_write(0x0A100000 - 32, b"\x00" * 32)
                self.mu.reg_write(UC_ARM_REG_SP, 0x0A100000 - 32)
                self.mu.reg_write(UC_ARM_REG_R0, sval)
                self.assertEqual(self._run(base + 0x4C, {base + 0x9C, base + 0x54, base + 0x88}), base + 0x9C)
                self.assertEqual(self.mu.reg_read(UC_ARM_REG_IP), int(syms[exp_sym], 16))

        # 6 Playback hooks
        pb_list = [
            ("pb_0", 0x03C9B004, 0x03C31A80), ("pb_1", 0x03CA1384, 0x03C31A80),
            ("pb_2", 0x03CA7160, 0x03C31A80), ("pb_3", 0x03CAD1F4, 0x03C31A80),
            ("pb_4", 0x03CB2C74, 0x03C31A80), ("pb_5", 0x03CB9918, 0x03C31A80),
        ]
        pb_obj = 0x0A042000
        self.mu.mem_write(0x01A3380C, struct.pack("<I", pb_obj))
        for pb_key, site, call_tgt in pb_list:
            for disp_idx, exp_sym in [(19, f"hs_widget_{pb_key}"), (20, f"lc_widget_{pb_key}")]:
                self._reset_regs()
                self.mu.mem_write(pb_obj + 0x449, bytes([disp_idx]))
                self.assertEqual(self._run(site - 4, {call_tgt}), call_tgt)
                self.assertEqual(self.mu.reg_read(UC_ARM_REG_R0), int(syms[exp_sym], 16))

        # 7 short-string badge hooks
        for site, reg in [
            (0x03BF60A4, UC_ARM_REG_R4), (0x03BF3200, UC_ARM_REG_R4),
            (0x03BF504C, UC_ARM_REG_R4), (0x03BF538C, UC_ARM_REG_R4),
            (0x03BF55F4, UC_ARM_REG_R4), (0x03FD1C04, UC_ARM_REG_R5),
            (0x03FD1CF4, UC_ARM_REG_R5),
        ]:
            for sid, exp_gfx in [(0x2014, bhl.HS_GFX_RAW), (0x201B, bhl.LC_GFX_RAW)]:
                self._reset_regs()
                self.mu.reg_write(reg, sid)
                stop = {0x03BF5D50, 0x00879180} if site == 0x03BF60A4 else {
                    0x008791C0, 0x00879200, 0x00879240, 0x00879280, 0x008792C0, 0x00879300
                }
                self._run(site - 4, stop)
                self.assertEqual(self.mu.reg_read(reg), exp_gfx)

    def test_09_all_10_menus_and_page_numbers(self) -> None:
        syms = self.manifest["symbols"]
        for name in ("still_1", "still_2", "movie_1", "movie_2"):
            vptr = int(syms[f"menu_{name}_vals"], 16)
            vals = [struct.unpack_from("<2I", self.ram, vptr + i * 8)[0] for i in range(18)]
            self.assertEqual(vals[10:15], [2, 4, 6, 25, 19], f"{name} order RA,FC,HS,LC,ACROS")
            self.assertEqual(vals[17], 0x7FFFFFFE)
            if name in ("still_2", "movie_2"):
                eptr = int(syms[f"menu_{name}_entries"], 16)
                self.assertEqual(struct.unpack_from("<I", self.ram, eptr + 12 * 48 + 36)[0], 0xFF00200F)
                self.assertEqual(struct.unpack_from("<I", self.ram, eptr + 13 * 48 + 36)[0], bhl.HS_GFX_PG14)
                self.assertEqual(struct.unpack_from("<I", self.ram, eptr + 14 * 48 + 36)[0], bhl.LC_GFX_PG15)

        for name in ("q_flat_1", "q_flat_2", "bkt1", "bkt2", "bkt3"):
            vptr = int(syms[f"menu_{name}_vals"], 16)
            vals = [struct.unpack_from("<2I", self.ram, vptr + i * 8)[0] for i in range(24)]
            self.assertEqual(vals[10:14], [2, 4, 6, 25], f"{name}")
            self.assertEqual(vals[23], 0x7FFFFFFE)

        vptr = int(syms["menu_raw_conv_vals"], 16)
        vals = [struct.unpack_from("<2I", self.ram, vptr + i * 8)[0] for i in range(24)]
        self.assertEqual(vals[10:14], [19, 20, 21, 22])
        self.assertEqual(vals[23], 0x7FFFFFFE)

    def test_10_dan_sunday_vg_non_zero_winding_hs_and_lc(self) -> None:
        # Real GFX100S GPU uses VG_NON_ZERO! Letters H, S, L, C MUST have total winding == 0!
        # Letter box in 36x36 badge: left letter x=4.2..16.4, right letter x=19.6..31.8, y=-10.3..-25.1
        for label, blob, probes_cutout, probe_body in [
            ("HS 36x36", build_all_hs_gvff()["small_36x36"][2], [(5.7, -17.7), (10.3, -17.7), (25.7, -17.7), (21.0, -13.0)], (18.0, -17.7)),
            ("LC 36x36", build_all_lc_gvff()["small_36x36"][2], [(5.7, -17.7), (10.3, -23.5), (21.0, -17.7), (25.7, -12.0)], (18.0, -17.7)),
        ]:
            polys = parse_gvff_subpaths(blob)
            self.assertNotEqual(total_winding(probe_body, polys), 0, f"{label} body filled")
            for pt in probes_cutout:
                self.assertEqual(total_winding(pt, polys), 0, f"{label} cutout @ {pt} must be hollow under VG_NON_ZERO!")

        # Verify all 3 top sub-LCD entries (FC=0x158D, HS=0x158E, LC=0x158F) & bounds
        for entry_addr, bmp_addr in [
            (0x046903B4, 0x04690400),
            (0x046903C0, 0x04690520),
            (0x046903CC, 0x04690640),
        ]:
            w, h, ptr = struct.unpack_from("<3I", self.ram, entry_addr)
            self.assertEqual((w, h, ptr), (54, 40, bmp_addr))
            self.assertTrue(any(self.ram[bmp_addr : bmp_addr + 280]))

        # Regression guard: GFX100S banner/card renderer skips pure white (1.0, 1.0, 1.0, 1.0)
        # and native cards/banners use w3 == 0 on all fill paths.
        syms = self.manifest["symbols"]
        for sym in (
            "gvff_hs_banner_350x68",
            "gvff_lc_banner_350x68",
            "gvff_hs_card_160x160",
            "gvff_lc_card_160x160",
        ):
            addr = int(syms[sym], 16)
            self.assertEqual(self.ram[addr : addr + 4], b"GVFF", sym)
            n_paths, n_paints = struct.unpack_from("<2I", self.ram, addr + 20)
            for pi in range(n_paints):
                r, g, b, a = struct.unpack_from("<4f", self.ram, addr + 56 + pi * 36 + 8)
                self.assertFalse(
                    r >= 0.995 and g >= 0.995 and b >= 0.995,
                    f"{sym} paint[{pi}] is pure white ({r:.3f},{g:.3f},{b:.3f},{a:.3f})",
                )
            poff = addr + 56 + n_paints * 36
            for ki in range(n_paths):
                mode, _, _, w3, _, _, _, _, _, _, _, cmds, cbytes = struct.unpack_from("<9I2f2I", self.ram, poff)
                if mode == 2:
                    self.assertEqual(w3, 0, f"{sym} path[{ki}] fill must have w3 == 0")
                poff += 56 + (cmds // 4) * 4 + cbytes


if __name__ == "__main__":
    unittest.main(verbosity=2)
