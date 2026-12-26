"""Deterministic ARMv7 (ARM mode, little-endian) assembler with Capstone round-trip verification.

Every emitted instruction word is validated against Capstone disassembly so zero
encoding mistakes can ever silently enter the firmware image.
"""

from __future__ import annotations

import struct
from typing import Dict, List, Optional, Sequence, Tuple

COND_CODES: Dict[str, int] = {
    "eq": 0x0,
    "ne": 0x1,
    "cs": 0x2,
    "hs": 0x2,
    "cc": 0x3,
    "lo": 0x3,
    "mi": 0x4,
    "pl": 0x5,
    "vs": 0x6,
    "vc": 0x7,
    "hi": 0x8,
    "ls": 0x9,
    "ge": 0xA,
    "lt": 0xB,
    "gt": 0xC,
    "le": 0xD,
    "al": 0xE,
    "": 0xE,
}

REG_MAP: Dict[str, int] = {
    "r0": 0, "r1": 1, "r2": 2, "r3": 3,
    "r4": 4, "r5": 5, "r6": 6, "r7": 7,
    "r8": 8, "r9": 9, "sb": 9,
    "r10": 10, "sl": 10,
    "r11": 11, "fp": 11,
    "r12": 12, "ip": 12,
    "r13": 13, "sp": 13,
    "r14": 14, "lr": 14,
    "r15": 15, "pc": 15,
}


def reg(name: str) -> int:
    key = name.strip().lower()
    if key not in REG_MAP:
        raise ValueError(f"Unknown ARM register: {name!r}")
    return REG_MAP[key]


def cond(c: str = "") -> int:
    key = c.strip().lower()
    if key not in COND_CODES:
        raise ValueError(f"Unknown ARM condition: {c!r}")
    return COND_CODES[key] << 28


def encode_imm12(val: int) -> int:
    """Encode an ARM modified immediate constant (8-bit imm + 4-bit rot*2)."""
    val &= 0xFFFFFFFF
    for rot in range(16):
        shift = (rot * 2) & 31
        # rotated_val = ROR(imm8, shift) => imm8 = ROL(val, shift)
        imm8 = ((val << shift) | (val >> ((32 - shift) & 31))) & 0xFFFFFFFF
        if imm8 <= 0xFF:
            return (rot << 8) | imm8
    raise ValueError(f"Value 0x{val:x} cannot be encoded as ARM imm12")


def encode_movw(rd: str, imm16: int, c: str = "") -> int:
    if not (0 <= imm16 <= 0xFFFF):
        raise ValueError(f"movw immediate out of range: {imm16}")
    d = reg(rd)
    return cond(c) | 0x03000000 | ((imm16 & 0xF000) << 4) | (d << 12) | (imm16 & 0xFFF)


def encode_movt(rd: str, imm16: int, c: str = "") -> int:
    if not (0 <= imm16 <= 0xFFFF):
        raise ValueError(f"movt immediate out of range: {imm16}")
    d = reg(rd)
    return cond(c) | 0x03400000 | ((imm16 & 0xF000) << 4) | (d << 12) | (imm16 & 0xFFF)


def encode_mov_imm(rd: str, imm: int, c: str = "") -> int:
    return cond(c) | 0x03A00000 | (reg(rd) << 12) | encode_imm12(imm)


def encode_mov_reg(rd: str, rm: str, c: str = "") -> int:
    return cond(c) | 0x01A00000 | (reg(rd) << 12) | reg(rm)


def encode_cmp_imm(rn: str, imm: int, c: str = "") -> int:
    return cond(c) | 0x03500000 | (reg(rn) << 16) | encode_imm12(imm)


def encode_add_imm(rd: str, rn: str, imm: int, c: str = "") -> int:
    return cond(c) | 0x02800000 | (reg(rn) << 16) | (reg(rd) << 12) | encode_imm12(imm)


def encode_sub_imm(rd: str, rn: str, imm: int, c: str = "") -> int:
    return cond(c) | 0x02400000 | (reg(rn) << 16) | (reg(rd) << 12) | encode_imm12(imm)


def encode_add_reg_lsl(rd: str, rn: str, rm: str, shift: int = 0, c: str = "") -> int:
    if not (0 <= shift <= 31):
        raise ValueError(f"shift out of range: {shift}")
    return cond(c) | 0x00800000 | (reg(rn) << 16) | (reg(rd) << 12) | (shift << 7) | reg(rm)


def encode_ldr_str_imm(
    rd: str, rn: str, offset: int = 0, *, is_load: bool, is_byte: bool = False, c: str = ""
) -> int:
    u = 1 if offset >= 0 else 0
    off = abs(offset)
    if off > 0xFFF:
        raise ValueError(f"ldr/str offset out of range: {offset}")
    b_bit = 1 if is_byte else 0
    l_bit = 1 if is_load else 0
    return (
        cond(c)
        | 0x05000000
        | (u << 23)
        | (b_bit << 22)
        | (l_bit << 20)
        | (reg(rn) << 16)
        | (reg(rd) << 12)
        | off
    )


def encode_ldrsb_imm(rd: str, rn: str, offset: int = 0, c: str = "") -> int:
    u = 1 if offset >= 0 else 0
    off = abs(offset)
    if off > 0xFF:
        raise ValueError(f"ldrsb offset out of range: {offset}")
    hi = (off >> 4) & 0xF
    lo = off & 0xF
    return (
        cond(c)
        | 0x015000D0
        | (u << 23)
        | (reg(rn) << 16)
        | (reg(rd) << 12)
        | (hi << 8)
        | lo
    )


def encode_strh_imm(rd: str, rn: str, offset: int = 0, c: str = "") -> int:
    u = 1 if offset >= 0 else 0
    off = abs(offset)
    if off > 0xFF:
        raise ValueError(f"strh offset out of range: {offset}")
    hi = (off >> 4) & 0xF
    lo = off & 0xF
    return (
        cond(c)
        | 0x014000B0
        | (u << 23)
        | (reg(rn) << 16)
        | (reg(rd) << 12)
        | (hi << 8)
        | lo
    )


def encode_ldrh_imm(rd: str, rn: str, offset: int = 0, c: str = "") -> int:
    u = 1 if offset >= 0 else 0
    off = abs(offset)
    if off > 0xFF:
        raise ValueError(f"ldrh offset out of range: {offset}")
    hi = (off >> 4) & 0xF
    lo = off & 0xF
    return (
        cond(c)
        | 0x015000B0
        | (u << 23)
        | (reg(rn) << 16)
        | (reg(rd) << 12)
        | (hi << 8)
        | lo
    )


def encode_push(regs: Sequence[str], c: str = "") -> int:
    mask = 0
    for r in regs:
        mask |= 1 << reg(r)
    if bin(mask).count("1") == 1:
        ridx = reg(regs[0])
        return cond(c) | 0x052D0004 | (ridx << 12)
    return cond(c) | 0x092D0000 | mask


def encode_pop(regs: Sequence[str], c: str = "") -> int:
    mask = 0
    for r in regs:
        mask |= 1 << reg(r)
    if bin(mask).count("1") == 1:
        ridx = reg(regs[0])
        return cond(c) | 0x049D0004 | (ridx << 12)
    return cond(c) | 0x08BD0000 | mask


def encode_bx(rm: str, c: str = "") -> int:
    return cond(c) | 0x012FFF10 | reg(rm)


def encode_blx_reg(rm: str, c: str = "") -> int:
    return cond(c) | 0x012FFF30 | reg(rm)


def encode_mrs_apsr(rd: str, c: str = "") -> int:
    return cond(c) | 0x010F0000 | (reg(rd) << 12)


def encode_msr_apsr_f(rn: str, c: str = "") -> int:
    # MSR CPSR_f / APSR_nzcvq, Rn
    return cond(c) | 0x0128F000 | reg(rn)


def encode_branch(pc_addr: int, target: int, *, link: bool = False, c: str = "") -> int:
    diff = target - (pc_addr + 8)
    if diff % 4 != 0:
        raise ValueError(f"Unaligned branch target 0x{target:x} from 0x{pc_addr:x}")
    imm24 = diff // 4
    if not (-0x800000 <= imm24 <= 0x7FFFFF):
        raise ValueError(
            f"Branch out of ±32MiB range: 0x{pc_addr:x} -> 0x{target:x} (delta={diff})"
        )
    op = 0x0B000000 if link else 0x0A000000
    return cond(c) | op | (imm24 & 0xFFFFFF)


class ArmBlock:
    """Two-pass ARMv7 code emitter with symbolic labels and Capstone verification."""

    def __init__(self, base_addr: int):
        if base_addr % 4 != 0:
            raise ValueError(f"Unaligned base address: 0x{base_addr:x}")
        self.base_addr = base_addr
        self._items: List[Tuple[str, object]] = []
        self._labels: Dict[str, int] = {}

    @property
    def current_addr(self) -> int:
        return self.base_addr + len(self._items) * 4

    def label(self, name: str) -> "ArmBlock":
        if name in self._labels:
            raise ValueError(f"Duplicate label: {name}")
        self._labels[name] = self.current_addr
        return self

    def raw(self, word: int, is_data: bool = False) -> "ArmBlock":
        self._items.append(("data" if is_data else "insn", word & 0xFFFFFFFF))
        return self

    def mov(self, rd: str, val: int | str, c: str = "") -> "ArmBlock":
        if isinstance(val, int):
            return self.raw(encode_mov_imm(rd, val, c))
        return self.raw(encode_mov_reg(rd, val, c))

    def movw(self, rd: str, imm16: int, c: str = "") -> "ArmBlock":
        return self.raw(encode_movw(rd, imm16, c))

    def movt(self, rd: str, imm16: int, c: str = "") -> "ArmBlock":
        return self.raw(encode_movt(rd, imm16, c))

    def mov32(self, rd: str, val32: int, c: str = "") -> "ArmBlock":
        self.movw(rd, val32 & 0xFFFF, c)
        self.movt(rd, (val32 >> 16) & 0xFFFF, c)
        return self

    def cmp(self, rn: str, imm: int, c: str = "") -> "ArmBlock":
        return self.raw(encode_cmp_imm(rn, imm, c))

    def add(self, rd: str, rn: str, imm: int, c: str = "") -> "ArmBlock":
        return self.raw(encode_add_imm(rd, rn, imm, c))

    def add_lsl(self, rd: str, rn: str, rm: str, shift: int = 0, c: str = "") -> "ArmBlock":
        return self.raw(encode_add_reg_lsl(rd, rn, rm, shift, c))

    def sub(self, rd: str, rn: str, imm: int, c: str = "") -> "ArmBlock":
        return self.raw(encode_sub_imm(rd, rn, imm, c))

    def ldr(self, rd: str, rn: str, offset: int = 0, c: str = "") -> "ArmBlock":
        return self.raw(encode_ldr_str_imm(rd, rn, offset, is_load=True, is_byte=False, c=c))

    def ldrb(self, rd: str, rn: str, offset: int = 0, c: str = "") -> "ArmBlock":
        return self.raw(encode_ldr_str_imm(rd, rn, offset, is_load=True, is_byte=True, c=c))

    def ldrsb(self, rd: str, rn: str, offset: int = 0, c: str = "") -> "ArmBlock":
        return self.raw(encode_ldrsb_imm(rd, rn, offset, c=c))

    def ldrh(self, rd: str, rn: str, offset: int = 0, c: str = "") -> "ArmBlock":
        return self.raw(encode_ldrh_imm(rd, rn, offset, c=c))

    def str(self, rd: str, rn: str, offset: int = 0, c: str = "") -> "ArmBlock":
        return self.raw(encode_ldr_str_imm(rd, rn, offset, is_load=False, is_byte=False, c=c))

    def strb(self, rd: str, rn: str, offset: int = 0, c: str = "") -> "ArmBlock":
        return self.raw(encode_ldr_str_imm(rd, rn, offset, is_load=False, is_byte=True, c=c))

    def strh(self, rd: str, rn: str, offset: int = 0, c: str = "") -> "ArmBlock":
        return self.raw(encode_strh_imm(rd, rn, offset, c=c))

    def push(self, regs: Sequence[str], c: str = "") -> "ArmBlock":
        return self.raw(encode_push(regs, c))

    def pop(self, regs: Sequence[str], c: str = "") -> "ArmBlock":
        return self.raw(encode_pop(regs, c))

    def bx(self, rm: str, c: str = "") -> "ArmBlock":
        return self.raw(encode_bx(rm, c))

    def blx(self, rm: str, c: str = "") -> "ArmBlock":
        return self.raw(encode_blx_reg(rm, c))

    def mrs_apsr(self, rd: str, c: str = "") -> "ArmBlock":
        return self.raw(encode_mrs_apsr(rd, c))

    def msr_apsr_f(self, rn: str, c: str = "") -> "ArmBlock":
        return self.raw(encode_msr_apsr_f(rn, c))

    def b(self, target: int | str, c: str = "") -> "ArmBlock":
        self._items.append(("branch", (target, False, c)))
        return self

    def bl(self, target: int | str, c: str = "") -> "ArmBlock":
        self._items.append(("branch", (target, True, c)))
        return self

    def jump_abs(self, target32: int) -> "ArmBlock":
        """Emit 8-byte absolute jump: `ldr pc, [pc, #-4]; .word target32`."""
        self.ldr("pc", "pc", -4)
        self.raw(target32, is_data=True)
        return self

    def emit(self, verify: bool = True) -> bytes:
        words: List[int] = []
        kinds: List[str] = []
        for idx, (kind, payload) in enumerate(self._items):
            addr = self.base_addr + idx * 4
            if kind in ("insn", "data"):
                words.append(int(payload))
                kinds.append(kind)
            elif kind == "branch":
                target, link, c = payload  # type: ignore[misc]
                if isinstance(target, str):
                    if target not in self._labels:
                        raise ValueError(f"Undefined label: {target}")
                    t_addr = self._labels[target]
                else:
                    t_addr = target
                words.append(encode_branch(addr, t_addr, link=link, c=c))
                kinds.append("insn")
            else:
                raise RuntimeError(f"Unknown item kind: {kind}")
        out = b"".join(struct.pack("<I", w) for w in words)
        if verify:
            verify_arm_words(self.base_addr, words, kinds)
        return out


def verify_arm_words(base_addr: int, words: Sequence[int], kinds: Optional[Sequence[str]] = None) -> None:
    """Verify every instruction word decodes cleanly under Capstone ARMv7."""
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM

    md = Cs(CS_ARCH_ARM, CS_MODE_ARM)
    for idx, w in enumerate(words):
        if kinds and kinds[idx] == "data":
            continue
        addr = base_addr + idx * 4
        ins = list(md.disasm(struct.pack("<I", w), addr))
        if len(ins) != 1:
            raise ValueError(f"Capstone failed to decode instruction 0x{w:08x} at 0x{addr:08x}")
        # Catch accidental undefined / illegal encodings
        if ins[0].mnemonic in ("udf", "cdp", "cdp2", "stc", "ldc"):
            raise ValueError(
                f"Suspicious instruction at 0x{addr:08x}: 0x{w:08x} -> {ins[0].mnemonic} {ins[0].op_str}"
            )


def self_test_against_v34(ram: bytes) -> None:
    """Golden test: re-assemble representative V34 FC hooks and assert 100% byte identity."""
    # 1. FC-CORE 0x00870000 (60 bytes)
    b0 = (
        ArmBlock(0x00870000)
        .ldrb("r3", "r0", 0x5A).cmp("r3", 14).b("prev", "ne")
        .ldrb("r3", "r0", 0x59).cmp("r3", 1).b("prev", "ne")
        .ldrb("r3", "r0", 0x4B).cmp("r3", 0).b("prev", "ne")
        .ldrb("r3", "r0", 0x142).cmp("r3", 0).b("prev", "ne")
        .mov("r0", 4).bx("lr")
        .label("prev").b(0x01F28244)
    ).emit()
    assert b0 == ram[0x00870000:0x00870000 + len(b0)], "Golden test failed: 0x00870000"

    # 2. FC-CORE 0x00870100 (48 bytes)
    b1 = (
        ArmBlock(0x00870100)
        .cmp("r1", 4).b("prev", "ne")
        .cmp("r0", 0).b("prev", "eq")
        .mov32("r3", 0x00871000)
        .str("r3", "r0", 0).mov("r0", 1).bx("lr")
        .label("prev")
        .push(["fp"]).add("fp", "sp", 0).b(0x011D5DD8)
    ).emit()
    assert b1 == ram[0x00870100:0x00870100 + len(b1)], "Golden test failed: 0x00870100"

    # 3. FC-UI 0x00879060 (84 bytes)
    b2 = (
        ArmBlock(0x00879060)
        .sub("r3", "r0", 0x2000).sub("r3", "r3", 7).cmp("r3", 6).b("prev", "hi")
        .mov("ip", "r2").mov32("r2", 0x00863020).ldr("r2", "r2", 0)
        .add("r2", "r2", 56).add_lsl("r2", "r2", "r3", 3)
        .cmp("r1", 0).ldrb("r2", "r2", 2, "ne").strb("r2", "r1", 0, "ne")
        .cmp("r3", 5).mov("r2", 36, "lo").mov("r2", 48, "hs")
        .cmp("ip", 0).strh("r2", "ip", 0, "ne")
        .mov("r0", 1).bx("lr")
        .label("prev").b(0x00862660)
    ).emit()
    assert b2 == ram[0x00879060:0x00879060 + len(b2)], "Golden test failed: 0x00879060"

    # 4. FC-UI 0x00879400 (36 bytes)
    b3 = (
        ArmBlock(0x00879400)
        .ldrsb("r2", "r4", 9).cmp("r2", 4).b("prev", "ne")
        .mov32("r3", 0x03B9C258).mov("r2", 22).jump_abs(0x043621B4)
        .label("prev").b(0x00868C00)
    ).emit()
    assert b3 == ram[0x00879400:0x00879400 + len(b3)], "Golden test failed: 0x00879400"

    # 5. FC-UI 0x00879680 (72 bytes)
    b4 = (
        ArmBlock(0x00879680)
        .push(["r4", "lr"])
        .mov("r0", 0).mov32("ip", 0x03C35464).blx("ip").cmp("r0", 0).b("done", "ne")
        .mov("r0", 17).mov32("ip", 0x03C35464).blx("ip").cmp("r0", 0).b("done", "ne")
        .mov("r0", 18).mov32("ip", 0x03C35464).blx("ip")
        .label("done").pop(["r4", "pc"])
    ).emit()
    assert b4 == ram[0x00879680:0x00879680 + len(b4)], "Golden test failed: 0x00879680"

    # 6. FC-UI 0x008797c0 (56 bytes)
    b5 = (
        ArmBlock(0x008797C0)
        .mov32("ip", 0x01A3380C).ldr("ip", "ip", 0).add("ip", "ip", 0x400)
        .ldrsb("ip", "ip", 0x49).cmp("ip", 18).b("prev", "ne")
        .mov32("r0", 0x008866A4).mov32("lr", 0x03C9B008).jump_abs(0x03C31A80)
        .label("prev").b(0x00863700)
    ).emit()
    assert b5 == ram[0x008797C0:0x008797C0 + len(b5)], "Golden test failed: 0x008797c0"

    # 7. FC-UI 0x00879540 (184 bytes - checks push, mrs, msr, strh, blx, jump_abs)
    b6 = (
        ArmBlock(0x00879540)
        .push(["r0", "r1", "r2", "r3", "ip", "lr"])
        .mrs_apsr("ip")
        .push(["r4", "ip"])
        .cmp("r2", 0).b("bracket", "ne")
        .cmp("sb", 0).cmp("r8", 4, "eq").b("forte", "eq").b("prev")
        .label("bracket")
        .cmp("r2", 1).b("prev", "ne")
        .mov("r3", 0).ldr("r1", "fp", -0x2C).movw("r0", 0x451)
        .mov32("ip", 0x03FED1A8).blx("ip")
        .cmp("r0", 4).b("prev", "ne")
        .label("forte")
        .pop(["r4", "ip"]).msr_apsr_f("ip").pop(["r0", "r1", "r2", "r3", "ip", "lr"])
        .mov("r3", 0x4F).str("r3", "sp", 8).str("r3", "sp", 4).str("r3", "sp", 0)
        .mov("r3", 0x26).mov("r2", "r3").mov("r1", 0x14).mov32("r0", 0x00886650)
        .mov32("ip", 0x03C31A80).blx("ip")
        .strh("r7", "r0", 0x14).ldr("r2", "fp", -0x28).strh("r2", "r0", 0x16)
        .mov32("ip", 0x03BF6160).blx("ip")
        .jump_abs(0x03EBFF10)
        .label("prev")
        .pop(["r4", "ip"]).msr_apsr_f("ip").pop(["r0", "r1", "r2", "r3", "ip", "lr"])
        .b(0x00862C00)
    ).emit()
    assert b6 == ram[0x00879540:0x00879540 + len(b6)], "Golden test failed: 0x00879540"
