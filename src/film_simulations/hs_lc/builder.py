"""Build GFX100S V34 + HS (HS Pure) + LC (Leica Oil) 4-slot SD-card RAM-boot custom firmware.

Adds TWO independent custom film simulation menus alongside existing RA (REALA ACE) and
FC (FORTE CHROME):
  - HS: HASSELBLAD HNCS (`hs_hncs_pure_16x16x16.bin`, slot 5 @ 0x046B0000, film_id=15, mode=23, setting=6)
  - LC: LEICA OIL       (`lc_leica_oil_16x16x16.bin`, slot 6 @ 0x046B8000, film_id=1,  mode=24, setting=25)

Relocates and extends setting-to-mode tables (0x014E3124, 0x014E2F24), flag tables,
RAW-conv byte table, all 10 menus, GVFF vector table (33 entries), 4-language UTF-16LE
string tables (28 entries), and top sub-LCD bitmaps (FC 0x158D, HS 0x158E, LC 0x158F).
Every pre-patch firmware address is fail-closed verified before overwriting.
"""

from __future__ import annotations

import hashlib
import json
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[3]

from gfx_sd.packing import PackedImage  # noqa: E402
from .arm_asm import ArmBlock, encode_branch, encode_movw, encode_movt  # noqa: E402
from .common import (  # noqa: E402
    BumpAllocator,
    expect_u32,
    patch_branch,
    patch_u32,
    unpack_v34,
    validate_lut_binary,
)
from .artwork import (  # noqa: E402
    build_all_hs_gvff,
    build_all_lc_gvff,
    build_hs_sublcd_bitmap,
    build_lc_sublcd_bitmap,
    save_hs_lc_artwork_preview,
)

# ---------------------------------------------------------------------------
# Locked Collision-Free Identifiers (RA, FC, HS, LC)
# ---------------------------------------------------------------------------
# HS: Hasselblad HNCS Pure
HS_SETTING_VAL = 6
HS_MODE = 23
HS_FILM_ID = 15
HS_LUT_SLOT = 5
HS_EXIF_ID = 22
HS_EXIF_META = 24
HS_MAKERNOTE = 0x0D00
HS_DISP_IDX = 19
HS_RAW_UIVAL = 21
HS_RAW_BYTE = 1
HS_SUBLCD_ID = 0x158E

HS_GFX_SMALL = 0xFF002011
HS_GFX_QUICK = 0xFF002012
HS_GFX_BKT   = 0xFF002013
HS_GFX_PB    = 0xFF002014
HS_GFX_BAN   = 0xFF002015
HS_GFX_CARD  = 0xFF002016
HS_GFX_PG14  = 0xFF002017  # Page number "14" -> LC card!
HS_GFX_RAW   = 0xFF002018

HS_STR_NAME_MENU = 0x200E
HS_STR_DESC_MENU = 0x200F
HS_STR_NAME_CARD = 0x2010
HS_STR_DESC_CARD = 0x2011
HS_STR_DESC_Q    = 0x2012
HS_STR_NAME_RAW  = 0x2013
HS_STR_SHORT     = 0x2014

# LC: Leica Oil (4th independent custom film sim)
LC_SETTING_VAL = 25   # 0x19
LC_MODE = 24          # 0x18
LC_FILM_ID = 1        # Unused stock legacy slot in 0..19 -> ZERO overflow in all 20-entry ISP tables!
LC_LUT_SLOT = 6
LC_EXIF_ID = 23
LC_EXIF_META = 25
LC_MAKERNOTE = 0x0E00
LC_DISP_IDX = 20
LC_RAW_UIVAL = 22
LC_RAW_BYTE = 17      # 0x11
LC_SUBLCD_ID = 0x158F

LC_GFX_SMALL = 0xFF002019
LC_GFX_QUICK = 0xFF00201A
LC_GFX_BKT   = 0xFF00201B
LC_GFX_PB    = 0xFF00201C
LC_GFX_BAN   = 0xFF00201D
LC_GFX_CARD  = 0xFF00201E
LC_GFX_PG15  = 0xFF00201F  # Page number "15" -> ACROS card!
LC_GFX_RAW   = 0xFF002020

LC_STR_NAME_MENU = 0x2015
LC_STR_DESC_MENU = 0x2016
LC_STR_NAME_CARD = 0x2017
LC_STR_DESC_CARD = 0x2018
LC_STR_DESC_Q    = 0x2019
LC_STR_NAME_RAW  = 0x201A
LC_STR_SHORT     = 0x201B

# Combined bounds
MAX_GFX_IDX = 0x20       # 33 entries (0..32)
MAX_GFX_ID_LO = 0x2020
MAX_STR_IDX = 0x1B       # 28 entries (0..27)
MAX_STR_ID_LO = 0x201B

# Static RAM Allocation Map (Verified 100% Zero in V34!)
CODE_BASE = 0x00887000
CODE_LIMIT = 0x00889000

HS_LUT_ADDR = 0x046B0000
LC_LUT_ADDR = 0x046B8000
GVFF_TBL_ADDR = 0x046C0000   # 33 x 12 = 396 B
STYLE_TBL_ADDR = 0x046C0200  # 28 x 2  = 56 B
DATA_ALLOC_START = 0x046C0400
DATA_ALLOC_LIMIT = 0x046F8000

# Sub-LCD layout (all zero past 0x046904D8 in V34)
SUBLCD_FC_ENTRY = 0x046903B4
SUBLCD_HS_ENTRY = 0x046903C0
SUBLCD_LC_ENTRY = 0x046903CC
SUBLCD_FC_BMP_OLD = 0x046903C0
SUBLCD_FC_BMP_NEW = 0x04690400
SUBLCD_HS_BMP_NEW = 0x04690520
SUBLCD_LC_BMP_NEW = 0x04690640

# Multi-language strings (matching exact meta widths/lines of RA & FC)
HS_STRINGS: Dict[str, List[Tuple[int, List[str]]]] = {
    "en": [
        (340, ["HASSELBLAD HNCS"]),
        (400, ["Hasselblad HNCS", "Pure natural color"]),
        (540, ["HASSELBLAD HNCS"]),
        (400, [
            "Hasselblad Natural Color",
            "Solution (HNCS Pure).",
            "Clear cobalt skies, pure",
            "emerald greens and clean",
            "neutral whites and skin.",
        ]),
        (600, ["Pure medium-format HNCS color", "with clear skies and natural skin."]),
        (440, ["HASSELBLAD HNCS"]),
        (80,  ["HS"]),
    ],
    "zh_cn": [
        (340, ["HASSELBLAD HNCS"]),
        (400, ["哈苏自然色彩", "纯净通透中画幅"]),
        (540, ["HASSELBLAD HNCS"]),
        (400, [
            "哈苏自然色彩方案 HNCS，",
            "纯净通透中画幅调色。",
            "清澈钴蓝天空与纯粹翠绿，",
            "白墙雪山干净无偏色，",
            "肤色自然层次细腻顺滑。",
        ]),
        (600, ["哈苏自然色彩与纯净通透层次，", "还原清澈蓝天与自然翠绿。"]),
        (440, ["HASSELBLAD HNCS"]),
        (80,  ["HS"]),
    ],
    "zh_tw": [
        (340, ["HASSELBLAD HNCS"]),
        (400, ["哈蘇自然色彩", "純淨通透中片幅"]),
        (540, ["HASSELBLAD HNCS"]),
        (400, [
            "哈蘇自然色彩方案 HNCS，",
            "純淨通透中片幅調色。",
            "清澈鈷藍天空與純粹翠綠，",
            "白牆雪山乾淨無偏色，",
            "膚色自然層次細膩順滑。",
        ]),
        (600, ["哈蘇自然色彩與純淨通透層次，", "還原清澈藍天與自然翠綠。"]),
        (440, ["HASSELBLAD HNCS"]),
        (80,  ["HS"]),
    ],
    "ja": [
        (340, ["HASSELBLAD HNCS"]),
        (400, ["ハッセル自然色", "澄んだ階調再現"]),
        (540, ["HASSELBLAD HNCS"]),
        (400, [
            "ハッセルブラッド自然色",
            "HNCS Pure の色再現。",
            "澄み渡る青空と純粋な緑、",
            "自然な肌と濁りのない白で",
            "透明感ある中判描写を実現。",
        ]),
        (600, ["ハッセルブラッド自然色と透明感で、", "澄んだ青空と純粋な緑を再現。"]),
        (440, ["HASSELBLAD HNCS"]),
        (80,  ["HS"]),
    ],
}

LC_STRINGS: Dict[str, List[Tuple[int, List[str]]]] = {
    "en": [
        (340, ["LEICA OIL"]),
        (400, ["Leica low-light oil", "Rich velvet depth"]),
        (540, ["LEICA OIL"]),
        (400, [
            "Dense Leica Oil profile.",
            "Deep charcoal blacks with",
            "glossy midtone sheen,",
            "ruby reds, pine greens",
            "and clean neutral whites.",
        ]),
        (600, ["Rich Leica Oil contrast and depth", "for rain, night and street light."]),
        (440, ["LEICA OIL"]),
        (80,  ["LC"]),
    ],
    "zh_cn": [
        (340, ["LEICA OIL"]),
        (400, ["徕卡暗光油润", "厚重德味质感"]),
        (540, ["LEICA OIL"]),
        (400, [
            "徕卡暗光油润德味调色，",
            "炭黑基底与立体高光过渡。",
            "浓厚宝石红与幽雾深松绿，",
            "金属与雨夜反光温润细腻，",
            "白墙与肤色保持干净自然。",
        ]),
        (600, ["徕卡暗光油润与厚重明暗层次，", "呈现雨夜与街拍的德味质感。"]),
        (440, ["LEICA OIL"]),
        (80,  ["LC"]),
    ],
    "zh_tw": [
        (340, ["LEICA OIL"]),
        (400, ["徠卡暗光油潤", "厚重德味質感"]),
        (540, ["LEICA OIL"]),
        (400, [
            "徠卡暗光油潤德味調色，",
            "炭黑基底與立體高光過渡。",
            "濃厚寶石紅與幽霧深松綠，",
            "金屬與雨夜反光溫潤細膩，",
            "白牆與膚色保持乾淨自然。",
        ]),
        (600, ["徠卡暗光油潤與厚重明暗層次，", "呈現雨夜與街拍的德味質感。"]),
        (440, ["LEICA OIL"]),
        (80,  ["LC"]),
    ],
    "ja": [
        (340, ["LEICA OIL"]),
        (400, ["ライカ暗所油潤", "重厚な立体階調"]),
        (540, ["LEICA OIL"]),
        (400, [
            "重厚なライカ調ルック。",
            "引き締まった黒と艶やかな",
            "ハイライト、深い赤と松緑。",
            "雨や暗所の質感を活かしつつ",
            "肌や白は自然に保持。",
        ]),
        (600, ["引き締まった黒と艶やかな階調で、", "雨や暗所に映える重厚な描写を実現。"]),
        (440, ["LEICA OIL"]),
        (80,  ["LC"]),
    ],
}


def extend_menu_pair(
    ram: bytearray,
    alloc: BumpAllocator,
    old_val_ptr: int,
    old_entry_ptr: int,
    insert_after_idx: int,
    new_items: Sequence[Tuple[int, Sequence[int]]],
    *,
    patch_pages: bool = False,
) -> Tuple[int, int, int]:
    """Insert HS and LC right after FC (idx 11) in a Fujifilm menu table."""
    pairs: List[Tuple[int, int]] = []
    i = 0
    while True:
        v, sub = struct.unpack_from("<2I", ram, old_val_ptr + i * 8)
        if v == 0x7FFFFFFE:
            term = (v, sub)
            break
        pairs.append((v, sub))
        i += 1
        if i > 40:
            raise RuntimeError(f"Unterminated menu at 0x{old_val_ptr:08x}")

    entries = [
        list(struct.unpack_from("<12I", ram, old_entry_ptr + k * 48))
        for k in range(len(pairs))
    ]
    fc_val = pairs[insert_after_idx][0]
    if fc_val not in (4, 20):
        raise ValueError(f"Expected FC at idx {insert_after_idx} of 0x{old_val_ptr:08x}, got val={fc_val}")

    ins_pos = insert_after_idx + 1
    for offset, (nv, ew) in enumerate(new_items):
        assert len(ew) == 12
        pairs.insert(ins_pos + offset, (nv, 0))
        entries.insert(ins_pos + offset, list(ew))

    if patch_pages:
        # HS gets 0xFF00200F (13), LC gets HS_GFX_PG14 (0xFF002017, 14), ACROS shifts to LC_GFX_PG15 (0xFF00201F, 15)
        hs_idx = ins_pos
        lc_idx = ins_pos + 1
        acros_idx = ins_pos + 2
        if pairs[acros_idx][0] != 19 or entries[acros_idx][9] != 0xFF00200F:
            raise ValueError(
                f"Expected ACROS with 0xFF00200F at idx {acros_idx}, got val={pairs[acros_idx][0]} icon=0x{entries[acros_idx][9]:x}"
            )
        entries[hs_idx][9] = 0xFF00200F
        entries[lc_idx][9] = HS_GFX_PG14
        entries[acros_idx][9] = LC_GFX_PG15

    val_blob = b"".join(struct.pack("<2I", v, s) for v, s in pairs) + struct.pack("<2I", *term)
    entry_blob = b"".join(struct.pack("<12I", *e) for e in entries)
    return alloc.write(val_blob, alignment=8), alloc.write(entry_blob, alignment=8), len(pairs)


def extend_flag_table_multi(
    ram: bytearray, alloc: BumpAllocator, old_ptr: int, additions: Sequence[Tuple[int, bytes]]
) -> int:
    rows: List[bytes] = []
    i = 0
    while True:
        off = old_ptr + i * 12
        v = struct.unpack_from("<I", ram, off)[0]
        if v == 0x7FFFFFFE:
            sentinel = bytes(ram[off : off + 12])
            break
        rows.append(bytes(ram[off : off + 12]))
        i += 1
        if i > 40:
            raise RuntimeError(f"Unterminated flag table at 0x{old_ptr:08x}")
    last_mode = struct.unpack_from("<I", rows[-1], 0)[0]
    if last_mode != 22:
        raise ValueError(f"Expected last mode=22 in 0x{old_ptr:08x}, got {last_mode}")
    for mode, fb in additions:
        assert len(fb) == 8
        rows.append(struct.pack("<I", mode) + fb)
    rows.append(sentinel)
    return alloc.write(b"".join(rows), alignment=4)


def _rel_label(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return path.name


def build_v34_hs_lc(
    v34_zip: Path | None = None,
    hs_lut_path: Path | None = None,
    lc_lut_path: Path | None = None,
    out_dir: Path | None = None,
    write_preview: bool = False,
) -> Dict[str, object]:
    v34_zip = v34_zip or (REPO_ROOT / "firmware/gfx100s-2.13-full-v34.zip")
    hs_lut_path = hs_lut_path or (REPO_ROOT / "assets/film_simulations/hs_hncs_pure_16x16x16.bin")
    lc_lut_path = lc_lut_path or (REPO_ROOT / "assets/film_simulations/lc_leica_oil_16x16x16.bin")
    out_dir = out_dir or (REPO_ROOT / "dist/v34-hs-lc")
    out_dir.mkdir(parents=True, exist_ok=True)

    hs_lut_bytes = hs_lut_path.read_bytes()
    lc_lut_bytes = lc_lut_path.read_bytes()
    validate_lut_binary(hs_lut_bytes)
    validate_lut_binary(lc_lut_bytes)

    init_bytes, ram, cfg_off = unpack_v34(v34_zip)

    # Confirm all target RAM regions are 100% zero in V34
    assert not any(ram[CODE_BASE:CODE_LIMIT]), "Code space 0x00887000..0x00889000 not zero!"
    assert not any(ram[HS_LUT_ADDR:DATA_ALLOC_LIMIT]), "Data space 0x046B0000..0x046F8000 not zero!"
    assert not any(ram[0x046904D8:0x04690800]), "Sub-LCD space 0x046904D8..0x04690800 not zero!"

    code_alloc = BumpAllocator(CODE_BASE, CODE_LIMIT, ram)
    data_alloc = BumpAllocator(DATA_ALLOC_START, DATA_ALLOC_LIMIT, ram)
    symbols: Dict[str, int] = {}

    # =========================================================================
    # 1. Inject Both 32 KiB 16x16x16 12-bit LUTs & Bump LUT Count 5 -> 7
    # =========================================================================
    ram[HS_LUT_ADDR : HS_LUT_ADDR + 32768] = hs_lut_bytes
    ram[LC_LUT_ADDR : LC_LUT_ADDR + 32768] = lc_lut_bytes
    patch_u32(ram, 0x01811C8C, 5, 7, "ISP LUT count 5->7")
    symbols["hs_lut"] = HS_LUT_ADDR
    symbols["lc_lut"] = LC_LUT_ADDR

    # Alias HS_FILM_ID = 15 -> Provia [0] in all 5 EEPROM calibration tables
    for tbl_base, exp15, provia0, name in [
        (0x028D2D70, 0xAB14, 0xAB08, "eeprom_2194d98[15]"),
        (0x028D2CD0, 0xAB40, 0xAB34, "eeprom_2194f08[15]"),
        (0x028D2D20, 0xAB2A, 0xAB1E, "eeprom_2194f20[15]"),
        (0x026FE4B0, 0xA78C, 0xA780, "eeprom_21957ec[15]"),
        (0x026FE500, 0xA7AA, 0xA79E, "eeprom_2195800[15]"),
    ]:
        patch_u32(ram, tbl_base + HS_FILM_ID * 4, exp15, provia0, name)

    # Alias LC_FILM_ID = 1 -> Provia [0] in ALL 12 film_id-indexed ISP tables!
    single_id1_patches = [
        (0x026FB4DC, 0x25CF5, 0x25CF4, "tbl_21927b0[1]"),
        (0x026FD25C, 0x216F6, 0x216F5, "tbl_2193a30[1]"),
        (0x026FD1BC, 0x21027, 0x21026, "tbl_2194010[1]"),
        (0x028D2D70, 0xAB09,  0xAB08,  "eeprom_2194d98[1]"),
        (0x028D2CD0, 0xAB35,  0xAB34,  "eeprom_2194f08[1]"),
        (0x028D2D20, 0xAB1F,  0xAB1E,  "eeprom_2194f20[1]"),
        (0x026FE4B0, 0xA781,  0xA780,  "eeprom_21957ec[1]"),
        (0x026FE500, 0xA79F,  0xA79E,  "eeprom_2195800[1]"),
        (0x028D5C2C, 0x25C04, 0x25C03, "tbl_2199000[1]"),
    ]
    for tbl_base, exp1, provia0, name in single_id1_patches:
        patch_u32(ram, tbl_base + LC_FILM_ID * 4, exp1, provia0, name)

    # Verify already-equal stock tables for LC_FILM_ID = 1
    expect_u32(ram, 0x026FD20C + LC_FILM_ID * 4, 0x21027, "tbl_2194008[1] == Provia")
    assert ram[0x026FEA04 + LC_FILM_ID] == 0, "byte_tbl_219a1d8[1] != 0"

    # 2D table 0x026FCBB4 (5 rows x 20 cols)
    cbb4_rows = [
        (0, 0x21548, 0x21547),
        (1, 0x21552, 0x21551),
        (2, 0x21566, 0x21565),
        (3, 0x2155C, 0x2155B),
        (4, 0x21572, 0x21571),
    ]
    for r, exp1, provia0 in cbb4_rows:
        patch_u32(ram, 0x026FCBB4 + (r * 20 + LC_FILM_ID) * 4, exp1, provia0, f"cbb4[{r}][1]")

    # 2D table 0x026FCD44 (5 rows x 20 cols; rows 2,4 are 0)
    cd44_rows = [
        (0, 0x2157E, 0x2157D),
        (1, 0x21588, 0x21587),
        (2, 0x00000, 0x00000),
        (3, 0x21592, 0x21591),
        (4, 0x00000, 0x00000),
    ]
    for r, exp1, provia0 in cd44_rows:
        patch_u32(ram, 0x026FCD44 + (r * 20 + LC_FILM_ID) * 4, exp1, provia0, f"cd44[{r}][1]")

    # =========================================================================
    # 2. Build & Place 16 GVFF Vector Icons (8 HS + 8 LC) + 33-Entry GVFF Table
    # =========================================================================
    hs_gvff = build_all_hs_gvff()
    lc_gvff = build_all_lc_gvff()
    gvff_order = [
        ("hs", hs_gvff, "small_36x36"),   # 0xFF002011 [17]
        ("hs", hs_gvff, "quick_80x48"),   # 0xFF002012 [18]
        ("hs", hs_gvff, "bkt_150x42"),    # 0xFF002013 [19]
        ("hs", hs_gvff, "pb_60x30"),      # 0xFF002014 [20]
        ("hs", hs_gvff, "banner_350x68"), # 0xFF002015 [21]
        ("hs", hs_gvff, "card_160x160"),  # 0xFF002016 [22]
        ("hs", hs_gvff, "page14_60x30"),  # 0xFF002017 [23]
        ("hs", hs_gvff, "raw_50x48"),     # 0xFF002018 [24]
        ("lc", lc_gvff, "small_36x36"),   # 0xFF002019 [25]
        ("lc", lc_gvff, "quick_80x48"),   # 0xFF00201A [26]
        ("lc", lc_gvff, "bkt_150x42"),    # 0xFF00201B [27]
        ("lc", lc_gvff, "pb_60x30"),      # 0xFF00201C [28]
        ("lc", lc_gvff, "banner_350x68"), # 0xFF00201D [29]
        ("lc", lc_gvff, "card_160x160"),  # 0xFF00201E [30]
        ("lc", lc_gvff, "page15_60x30"),  # 0xFF00201F [31]
        ("lc", lc_gvff, "raw_50x48"),     # 0xFF002020 [32]
    ]
    gvff_table = bytearray(ram[0x00883904 : 0x00883904 + 17 * 12])
    assert len(gvff_table) == 204
    for prefix, bucket, key in gvff_order:
        w, h, blob = bucket[key]
        ptr = data_alloc.write(blob, alignment=4)
        symbols[f"gvff_{prefix}_{key}"] = ptr
        gvff_table.extend(struct.pack("<2H2I", w, h, 1, ptr))
    assert len(gvff_table) == 33 * 12
    ram[GVFF_TBL_ADDR : GVFF_TBL_ADDR + len(gvff_table)] = gvff_table
    symbols["gvff_table"] = GVFF_TBL_ADDR

    for addr in (0x00860030, 0x00860170, 0x008601DC):
        patch_u32(ram, addr, encode_movw("r2", 0x3904), encode_movw("r2", GVFF_TBL_ADDR & 0xFFFF), f"gvff ptr lo @0x{addr:x}")
        patch_u32(ram, addr + 4, encode_movt("r2", 0x0088), encode_movt("r2", GVFF_TBL_ADDR >> 16), f"gvff ptr hi @0x{addr+4:x}")
    for addr in (
        0x00860028, 0x00860108, 0x00860168, 0x008601C8,
        0x00860248, 0x00860288, 0x008602C8, 0x00860398,
        0x008603D8, 0x00860418, 0x00860458, 0x00860498, 0x008604D8,
    ):
        patch_u32(ram, addr, 0xE3530010, 0xE3530000 | MAX_GFX_IDX, f"gvff cmp #0x10->#0x20 @0x{addr:x}")
    for addr in (
        0x0086024C, 0x0086028C, 0x008602CC, 0x0086039C,
        0x008603DC, 0x0086041C, 0x0086045C, 0x0086049C, 0x008604DC,
    ):
        patch_u32(ram, addr, encode_movw("r3", 0x2010, "ls"), encode_movw("r3", MAX_GFX_ID_LO, "ls"), f"gvff movwls @0x{addr:x}")

    # =========================================================================
    # 3. Extended 28-Entry Style Table & 4-Language UTF-16LE String Tables
    # =========================================================================
    old_styles = bytes(ram[0x008839D0 : 0x008839D0 + 14 * 2])
    hs_styles = struct.pack("<7H", 0x0CD4, 0x00D9, 0x0D6E, 0x0D6F, 0x0D70, 0x00A2, 0x00A1)
    lc_styles = struct.pack("<7H", 0x0CD4, 0x00D9, 0x0D6E, 0x0D6F, 0x0D70, 0x00A2, 0x00A1)
    style_table = old_styles + hs_styles + lc_styles
    assert len(style_table) == 28 * 2
    ram[STYLE_TBL_ADDR : STYLE_TBL_ADDR + len(style_table)] = style_table
    symbols["style_table"] = STYLE_TBL_ADDR

    old_lang_map = {
        "en":    0x00883C9C,
        "zh_cn": 0x00883EC4,
        "zh_tw": 0x008840EC,
        "ja":    0x00884324,
    }
    new_lang_ptrs: Dict[str, int] = {}
    for lang_key, old_lp in old_lang_map.items():
        tbl = bytearray(ram[old_lp : old_lp + 14 * 8])
        for group in (HS_STRINGS[lang_key], LC_STRINGS[lang_key]):
            for width, lines in group:
                line_descs = bytearray()
                for text in lines:
                    raw_u16 = text.encode("utf-16le") + b"\x00\x00"
                    s_ptr = data_alloc.write(raw_u16, alignment=2)
                    line_descs.extend(struct.pack("<3I", s_ptr, 0x00640064, 0))
                d_ptr = data_alloc.write(bytes(line_descs), alignment=4)
                meta = (len(lines) << 16) | (width & 0xFFFF)
                tbl.extend(struct.pack("<2I", meta, d_ptr))
        assert len(tbl) == 28 * 8
        new_lp = data_alloc.write(bytes(tbl), alignment=4)
        new_lang_ptrs[lang_key] = new_lp
        symbols[f"lang_table_{lang_key}"] = new_lp

    old_to_new_lang = {old_lang_map[k]: new_lang_ptrs[k] for k in old_lang_map}
    patch_u32(ram, 0x00863020, 0x00883C9C, new_lang_ptrs["en"], "initial lang ptr 0x00863020")
    for i in range(35):
        slot = 0x00863400 + i * 4
        cur = struct.unpack_from("<I", ram, slot)[0]
        if cur not in old_to_new_lang:
            raise ValueError(f"Unexpected lang ptr 0x{cur:08x} at 0x{slot:08x}")
        struct.pack_into("<I", ram, slot, old_to_new_lang[cur])

    for addr in (0x00860904, 0x00860944, 0x00860984, 0x008609C4, 0x00860A04, 0x00860A44, 0x00860A84, 0x00860AC4):
        patch_u32(ram, addr, 0xE35C000D, 0xE35C0000 | MAX_STR_IDX, f"str cmp ip @0x{addr:x}")
        patch_u32(ram, addr + 4, encode_movw("r3", 0x200D, "ls"), encode_movw("r3", MAX_STR_ID_LO, "ls"), f"str movwls @0x{addr+4:x}")
    for addr in (
        0x00862304, 0x00862364, 0x008623C4, 0x00862424, 0x00862484,
        0x00862544, 0x008625A4, 0x00862604, 0x00862664, 0x008626C4,
        0x00862724, 0x00862784, 0x008627E4, 0x00862844, 0x008628A4,
    ):
        patch_u32(ram, addr, 0xE353000D, 0xE3530000 | MAX_STR_IDX, f"str cmp r3 @0x{addr:x}")
    patch_u32(ram, 0x008624E4, 0xE35C000D, 0xE35C0000 | MAX_STR_IDX, "str cmp ip @0x008624e4")
    for addr in (0x00862904, 0x00862964, 0x008629C4, 0x00862A24, 0x00862A90, 0x00862AE8, 0x00862B48):
        patch_u32(ram, addr, 0xE353000D, 0xE3530000 | MAX_STR_IDX, f"str cmp r3 @0x{addr:x}")
        patch_u32(ram, addr + 4, encode_movw("r3", 0x200D, "ls"), encode_movw("r3", MAX_STR_ID_LO, "ls"), f"str movwls @0x{addr+4:x}")
    for addr in (0x008626CC, 0x0086272C, 0x00862794, 0x008627EC, 0x0086284C, 0x008628AC):
        patch_u32(ram, addr, encode_movw("ip", 0x39D0), encode_movw("ip", STYLE_TBL_ADDR & 0xFFFF), f"style ptr lo @0x{addr:x}")
        patch_u32(ram, addr + 4, encode_movt("ip", 0x0088), encode_movt("ip", STYLE_TBL_ADDR >> 16), f"style ptr hi @0x{addr+4:x}")

    # =========================================================================
    # 4. Top Sub-LCD Bitmaps (FC 0x158D, HS 0x158E, LC 0x158F) & 3 Bounds
    # =========================================================================
    expect_u32(ram, SUBLCD_FC_ENTRY, 54, "FC sublcd w")
    expect_u32(ram, SUBLCD_FC_ENTRY + 4, 40, "FC sublcd h")
    expect_u32(ram, SUBLCD_FC_ENTRY + 8, SUBLCD_FC_BMP_OLD, "FC sublcd ptr")
    fc_sub_bmp = bytes(ram[SUBLCD_FC_BMP_OLD : SUBLCD_FC_BMP_OLD + 280])
    hs_sub_bmp = build_hs_sublcd_bitmap(fc_sub_bmp)
    lc_sub_bmp = build_lc_sublcd_bitmap(fc_sub_bmp)

    ram[SUBLCD_FC_BMP_OLD : SUBLCD_FC_BMP_OLD + 280] = b"\x00" * 280
    ram[SUBLCD_FC_BMP_NEW : SUBLCD_FC_BMP_NEW + 280] = fc_sub_bmp
    struct.pack_into("<I", ram, SUBLCD_FC_ENTRY + 8, SUBLCD_FC_BMP_NEW)
    struct.pack_into("<3I", ram, SUBLCD_HS_ENTRY, 54, 40, SUBLCD_HS_BMP_NEW)
    ram[SUBLCD_HS_BMP_NEW : SUBLCD_HS_BMP_NEW + 280] = hs_sub_bmp
    struct.pack_into("<3I", ram, SUBLCD_LC_ENTRY, 54, 40, SUBLCD_LC_BMP_NEW)
    ram[SUBLCD_LC_BMP_NEW : SUBLCD_LC_BMP_NEW + 280] = lc_sub_bmp
    symbols["sublcd_hs_bmp"] = SUBLCD_HS_BMP_NEW
    symbols["sublcd_lc_bmp"] = SUBLCD_LC_BMP_NEW

    patch_u32(ram, 0x0124C0C0, encode_movw("lr", 0x158C), encode_movw("lr", 0x158E), "sublcd bound1 0x158c->0x158e")
    patch_u32(ram, 0x0124C71C, encode_movw("ip", 0x158C), encode_movw("ip", 0x158E), "sublcd bound2 0x158c->0x158e")
    patch_u32(ram, 0x0124D0B0, encode_movw("r0", 0x158D), encode_movw("r0", 0x158F), "sublcd bound3 0x158d->0x158f")

    # =========================================================================
    # 5. Relocate & Extend Setting-to-Mode Maps, Flag Tables, RAW Bytes & All 10 Menus
    # =========================================================================
    # 5a. Relocate & extend 0x014E3124 (9 ptrs at 0x017D64F4..0x017D6514)
    map_3124_rows = bytearray(ram[0x014E3124 : 0x014E3124 + 25 * 16])
    expect_u32(map_3124_rows, 6 * 16 + 4, 0x7FFFFFFE, "3124[6].w1")
    expect_u32(map_3124_rows, 6 * 16 + 8, 6,          "3124[6].w2")
    expect_u32(map_3124_rows, 6 * 16 + 12, 0x7FFFFFFE, "3124[6].w3")
    expect_u32(ram, 0x014E3124 + 25 * 16, 0xFFFF, "3124 terminator")
    struct.pack_into("<4I", map_3124_rows, 6 * 16, 7, HS_RAW_UIVAL, HS_MODE, 0x16)
    # col0 in 0x014E3124 / 0x014E2F24 is ALWAYS (setting_val + 1): RA=3, FC=5, HS=7, LC=26!
    map_3124_rows.extend(struct.pack("<4I", LC_SETTING_VAL + 1, LC_RAW_UIVAL, LC_MODE, 0x17))
    map_3124_rows.extend(struct.pack("<4I", 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF))
    new_map_3124 = data_alloc.write(bytes(map_3124_rows), alignment=4)
    for slot in range(0x017D64F4, 0x017D6518, 4):
        patch_u32(ram, slot, 0x014E3124, new_map_3124, f"map_3124 ptr @0x{slot:x}")
    symbols["map_014e3124_ext"] = new_map_3124

    # 5b. Relocate & extend 0x014E2F24 (7 ptrs: 0x017D6520..0x017D6534 + 0x017D6540)
    map_2f24_rows = bytearray(ram[0x014E2F24 : 0x014E2F24 + 24 * 16])
    expect_u32(map_2f24_rows, 6 * 16 + 4, 0x7FFFFFFE, "2f24[6].w1")
    expect_u32(map_2f24_rows, 6 * 16 + 8, 6,          "2f24[6].w2")
    expect_u32(map_2f24_rows, 6 * 16 + 12, 0x7FFFFFFE, "2f24[6].w3")
    expect_u32(ram, 0x014E2F24 + 24 * 16, 0xFFFF, "2f24 terminator")
    struct.pack_into("<4I", map_2f24_rows, 6 * 16, 7, HS_RAW_UIVAL, HS_MODE, 0x16)
    map_2f24_rows.extend(struct.pack("<4I", 0x7FFFFFFE, 0x7FFFFFFE, 0x7FFFFFFE, 0x7FFFFFFE))
    map_2f24_rows.extend(struct.pack("<4I", LC_SETTING_VAL + 1, LC_RAW_UIVAL, LC_MODE, 0x17))
    map_2f24_rows.extend(struct.pack("<4I", 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF))
    new_map_2f24 = data_alloc.write(bytes(map_2f24_rows), alignment=4)
    for slot in [0x017D6520, 0x017D6524, 0x017D6528, 0x017D652C, 0x017D6530, 0x017D6534, 0x017D6540]:
        patch_u32(ram, slot, 0x014E2F24, new_map_2f24, f"map_2f24 ptr @0x{slot:x}")
    symbols["map_014e2f24_ext"] = new_map_2f24

    # 5c. Relocate & extend flag tables (0x451 & 0x45c/d/e) with HS (23) + LC (24)
    new_still_flg = extend_flag_table_multi(
        ram,
        data_alloc,
        0x01427E80,
        [(HS_MODE, bytes.fromhex("0101010101010000")), (LC_MODE, bytes.fromhex("0101010101010000"))],
    )
    patch_u32(ram, 0x01426478, 0x01427E80, new_still_flg, "setting 0x451 flag table ptr")
    symbols["flag_table_0451"] = new_still_flg

    for ptr_site, old_tbl, name in [
        (0x01426738, 0x00885D08, "bkt1_flags"),
        (0x01426740, 0x00885E10, "bkt2_flags"),
        (0x01426748, 0x00885F18, "bkt3_flags"),
    ]:
        new_tbl = extend_flag_table_multi(
            ram,
            data_alloc,
            old_tbl,
            [(HS_MODE, bytes.fromhex("0001010101000000")), (LC_MODE, bytes.fromhex("0001010101000000"))],
        )
        patch_u32(ram, ptr_site, old_tbl, new_tbl, f"{name} ptr")
        symbols[name] = new_tbl

    # 5d. Extend RAW-conv byte table (0x017D6E44 -> 0x008864F0): append HS (1) + LC (17)
    raw_rows = bytes(ram[0x008864F0 : 0x008864F0 + 21 * 16])
    expect_u32(ram, 0x00886638, 4, "FC raw_byte=4")
    expect_u32(ram, 0x00886640, 0x0000FFFF, "terminator of 0x008864f0")
    new_raw_bytes = data_alloc.write(
        raw_rows
        + struct.pack("<4I", 0x7FFFFFFE, 0x7FFFFFFE, HS_RAW_BYTE, 0x7FFFFFFE)
        + struct.pack("<4I", 0x7FFFFFFE, 0x7FFFFFFE, LC_RAW_BYTE, 0x7FFFFFFE)
        + struct.pack("<4I", 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF),
        alignment=4,
    )
    patch_u32(ram, 0x017D6E44, 0x008864F0, new_raw_bytes, "raw_byte table ptr 0x017d6e44")
    symbols["raw_byte_table"] = new_raw_bytes

    # 5e. Extend ALL 10 Menu Tables (inserting HS @ 12 and LC @ 13 right after FC @ 11!)
    hs_full_entry = [
        0x2BE, 0, HS_STR_NAME_MENU, HS_STR_DESC_MENU,
        HS_GFX_SMALL, 0, HS_GFX_SMALL, HS_STR_NAME_CARD,
        HS_GFX_CARD, 0xFF00200F, HS_STR_DESC_CARD, HS_STR_DESC_Q,
    ]
    lc_full_entry = [
        0x2BE, 0, LC_STR_NAME_MENU, LC_STR_DESC_MENU,
        LC_GFX_SMALL, 0, LC_GFX_SMALL, LC_STR_NAME_CARD,
        LC_GFX_CARD, HS_GFX_PG14, LC_STR_DESC_CARD, LC_STR_DESC_Q,
    ]
    hs_q_entry = [0x82E, 0, 0, 0, HS_GFX_QUICK, 0, 0, 0, 0, 0, 0, 0]
    lc_q_entry = [0x82E, 0, 0, 0, LC_GFX_QUICK, 0, 0, 0, 0, 0, 0, 0]
    hs_bkt_entry = [0, HS_GFX_BKT, HS_STR_NAME_MENU, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    lc_bkt_entry = [0, LC_GFX_BKT, LC_STR_NAME_MENU, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    hs_raw_entry = [0, HS_STR_SHORT, 0, HS_STR_NAME_RAW, 0, 0, 0, 0, 0, 0, 0, 0]
    lc_raw_entry = [0, LC_STR_SHORT, 0, LC_STR_NAME_RAW, 0, 0, 0, 0, 0, 0, 0, 0]

    pair_full = [(HS_SETTING_VAL, hs_full_entry), (LC_SETTING_VAL, lc_full_entry)]
    pair_q    = [(HS_SETTING_VAL, hs_q_entry),    (LC_SETTING_VAL, lc_q_entry)]
    pair_bkt  = [(HS_SETTING_VAL, hs_bkt_entry),  (LC_SETTING_VAL, lc_bkt_entry)]
    pair_raw  = [(HS_RAW_UIVAL,   hs_raw_entry),  (LC_RAW_UIVAL,   lc_raw_entry)]

    menu_specs = [
        ("still_1",  [0x0150F87C, 0x0150F89C], 0x0088D000, 0x0088D080, pair_full, False),
        ("still_2",  [0x0150F984],             0x008843E8, 0x00884468, pair_full, True),
        ("q_flat_1", [0x0152A12C],             0x0088D350, 0x0088D400, pair_q,    False),
        ("q_flat_2", [0x0152A14C],             0x00884738, 0x008847E8, pair_q,    False),
        ("movie_1",  [0x0153A89C, 0x0153A8BC], 0x0088D7F0, 0x0088D870, pair_full, False),
        ("movie_2",  [0x0153A8DC, 0x0153A8FC], 0x00884BD8, 0x00884C58, pair_full, True),
        ("bkt1",     [0x0153935C],             0x00884F28, 0x00884FD8, pair_bkt,  False),
        ("bkt2",     [0x015397DC],             0x008853C8, 0x00885478, pair_bkt,  False),
        ("bkt3",     [0x01539C5C],             0x00885868, 0x00885918, pair_bkt,  False),
        ("raw_conv", [0x01522C24],             0x00886020, 0x008860D0, pair_raw,  False),
    ]
    for name, hdr_sites, old_v, old_e, new_items, fix_pages in menu_specs:
        nv, ne, count = extend_menu_pair(
            ram, data_alloc, old_v, old_e, 11, new_items, patch_pages=fix_pages
        )
        for site in hdr_sites:
            patch_u32(ram, site, old_v, nv, f"{name} vals ptr @0x{site:x}")
            patch_u32(ram, site + 4, old_e, ne, f"{name} entries ptr @0x{site+4:x}")
        symbols[f"menu_{name}_vals"] = nv
        symbols[f"menu_{name}_entries"] = ne

    # =========================================================================
    # 6. Clone 30 FC 84-Byte OSD / Playback / Sub-LCD Widget Structs (15 HS + 15 LC)
    # =========================================================================
    osd_templates = [
        ("osd_0540", 0x00886650, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("pb_0",     0x008866A4, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("pb_1",     0x008866F8, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("pb_2",     0x0088674C, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("pb_3",     0x008867A0, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("pb_4",     0x008867F4, 0xFF00200B, HS_GFX_PB,    LC_GFX_PB),
        ("pb_5",     0x00886848, 0xFF00200B, HS_GFX_PB,    LC_GFX_PB),
        ("sublcd",   0x0088689C, 0x0000158D, HS_SUBLCD_ID, LC_SUBLCD_ID),
        ("osd_0d00", 0x00886944, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("osd_0e00", 0x008869EC, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("osd_0f00", 0x00886A94, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("osd_1000", 0x00886B3C, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("osd_1100", 0x00886BE4, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("osd_1200", 0x00886C8C, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
        ("osd_1300", 0x00886D34, 0xFF002008, HS_GFX_SMALL, LC_GFX_SMALL),
    ]
    hs_osd: Dict[str, int] = {}
    lc_osd: Dict[str, int] = {}
    for key, src_addr, old_res, hs_res, lc_res in osd_templates:
        base_blob = bytearray(ram[src_addr : src_addr + 84])
        expect_u32(base_blob, 4, old_res, f"OSD template {key} res_id")
        b_hs = bytearray(base_blob)
        struct.pack_into("<I", b_hs, 4, hs_res)
        hs_osd[key] = data_alloc.write(bytes(b_hs), alignment=4)
        symbols[f"hs_widget_{key}"] = hs_osd[key]
        b_lc = bytearray(base_blob)
        struct.pack_into("<I", b_lc, 4, lc_res)
        lc_osd[key] = data_alloc.write(bytes(b_lc), alignment=4)
        symbols[f"lc_widget_{key}"] = lc_osd[key]

    # =========================================================================
    # 7. Emit Unified HS + LC CORE ARMv7 Bridges (0x00887000+)
    # =========================================================================
    def emit_fn(name: str, builder_fn) -> int:
        addr = code_alloc.align(4)
        blk = ArmBlock(addr)
        builder_fn(blk)
        code = blk.emit(verify=True)
        written = code_alloc.write(code, alignment=4)
        assert written == addr
        symbols[name] = addr
        return addr

    # 7a. ISP film_id -> LUT slot (15 -> 5, 1 -> 6)
    a_core_0000 = emit_fn("hslc_core_0000", lambda b: (
        b.ldrb("r3", "r0", 0x5A)
         .cmp("r3", HS_FILM_ID).mov("r2", HS_LUT_SLOT, "eq").b("chk_flags", "eq")
         .cmp("r3", LC_FILM_ID).mov("r2", LC_LUT_SLOT, "eq").b("chk_flags", "eq")
         .b("prev")
         .label("chk_flags")
         .ldrb("r3", "r0", 0x59).cmp("r3", 1).b("prev", "ne")
         .ldrb("r3", "r0", 0x4B).cmp("r3", 0).b("prev", "ne")
         .ldrb("r3", "r0", 0x142).cmp("r3", 0).b("prev", "ne")
         .mov("r0", "r2").bx("lr")
         .label("prev").b(0x00870000)
    ))
    patch_branch(ram, 0x02198FC4, 0x00870000, a_core_0000, "hook 0x02198fc4 -> hslc_core_0000")

    # 7b. LUT getter (slot 5 -> 0x046B0000, slot 6 -> 0x046B8000)
    a_core_0100 = emit_fn("hslc_core_0100", lambda b: (
        b.cmp("r1", HS_LUT_SLOT).b("is_hs", "eq")
         .cmp("r1", LC_LUT_SLOT).b("is_lc", "eq")
         .b("prev")
         .label("is_hs")
         .cmp("r0", 0).b("prev", "eq")
         .mov32("r3", HS_LUT_ADDR).str("r3", "r0", 0).mov("r0", 1).bx("lr")
         .label("is_lc")
         .cmp("r0", 0).b("prev", "eq")
         .mov32("r3", LC_LUT_ADDR).str("r3", "r0", 0).mov("r0", 1).bx("lr")
         .label("prev").b(0x00870100)
    ))
    patch_u32(ram, 0x011D5DD4, 0x00870100, a_core_0100, "hook 0x011d5dd4 -> hslc_core_0100")

    # 7c. mode -> film_id (23 -> 15, 24 -> 1)
    a_core_0180 = emit_fn("hslc_core_0180", lambda b: (
        b.cmp("r1", HS_MODE).mov("r3", HS_FILM_ID, "eq").b(0x021A5688, "eq")
         .cmp("r1", LC_MODE).mov("r3", LC_FILM_ID, "eq").b(0x021A5688, "eq")
         .b(0x00870180)
    ))
    patch_branch(ram, 0x021A55A0, 0x00870180, a_core_0180, "hook 0x021a55a0 -> hslc_core_0180")

    # 7d. Accept LUT slots 5 & 6
    a_core_01c0 = emit_fn("hslc_core_01c0", lambda b: (
        b.cmp("r0", HS_LUT_SLOT).b(0x021990DC, "eq")
         .cmp("r0", LC_LUT_SLOT).b(0x021990DC, "eq")
         .b(0x008701C0)
    ))
    patch_branch(ram, 0x021990D0, 0x008701C0, a_core_01c0, "hook 0x021990d0 -> hslc_core_01c0")

    # 7e. exif_id -> MakerNote 0x1401 (22 -> 0x0D00, 23 -> 0x0E00)
    a_core_0300 = emit_fn("hslc_core_0300", lambda b: (
        b.cmp("r3", HS_EXIF_ID).mov("r0", HS_MAKERNOTE, "eq").b(0x0230A7A8, "eq")
         .cmp("r3", LC_EXIF_ID).mov("r0", LC_MAKERNOTE, "eq").b(0x0230A7A8, "eq")
         .b(0x00870300)
    ))
    patch_branch(ram, 0x0230A65C, 0x00870300, a_core_0300, "hook 0x0230a65c -> hslc_core_0300")

    # 7f. mode -> exif_id (23 -> 22, 24 -> 23)
    a_core_0340 = emit_fn("hslc_core_0340", lambda b: (
        b.cmp("r3", HS_MODE).mov("r3", HS_EXIF_ID, "eq").str("r3", "r4", 0x21D, "eq").b(0x02326514, "eq")
         .cmp("r3", LC_MODE).mov("r3", LC_EXIF_ID, "eq").str("r3", "r4", 0x21D, "eq").b(0x02326514, "eq")
         .b(0x00870340)
    ))
    patch_branch(ram, 0x02326404, 0x00870340, a_core_0340, "hook 0x02326404 -> hslc_core_0340")

    # 7g. exif_id -> exif_meta byte (22 -> 24, 23 -> 25)
    a_core_0260 = emit_fn("hslc_core_0260", lambda b: (
        b.ldr("r1", "r5", 0x21D)
         .cmp("r1", HS_EXIF_ID).mov("r3", HS_EXIF_META, "eq").strb("r3", "r4", 5, "eq").b(0x02327868, "eq")
         .cmp("r1", LC_EXIF_ID).mov("r3", LC_EXIF_META, "eq").strb("r3", "r4", 5, "eq").b(0x02327868, "eq")
         .b(0x00870260)
    ))
    patch_branch(ram, 0x023277F4, 0x00870260, a_core_0260, "hook 0x023277f4 -> hslc_core_0260")

    # 7h. MakerNote -> disp_idx (0x0D00 -> 19, 0x0E00 -> 20)
    a_core_02a0 = emit_fn("hslc_core_02a0", lambda b: (
        b.cmp("r1", HS_MAKERNOTE).mov("r3", HS_DISP_IDX, "eq").strb("r3", "r0", 0x3A9, "eq").bx("lr", "eq")
         .cmp("r1", LC_MAKERNOTE).mov("r3", LC_DISP_IDX, "eq").strb("r3", "r0", 0x3A9, "eq").bx("lr", "eq")
         .b(0x008702A0)
    ))
    patch_u32(ram, 0x043390F4, 0x008702A0, a_core_02a0, "hook 0x043390f4 -> hslc_core_02a0")

    # 7i. 4 mode==23/24 dispatch bridges
    for cname, site, fc_tgt, reg_name, eq_tgt in [
        ("hslc_core_0380", 0x02309F68, 0x00870380, "r2", 0x0230A050),
        ("hslc_core_03c0", 0x02309FDC, 0x008703C0, "r3", 0x0230A1B4),
        ("hslc_core_0400", 0x022B11F4, 0x00870400, "r3", 0x022B131C),
        ("hslc_core_0440", 0x022B125C, 0x00870440, "r3", 0x022B12C0),
    ]:
        fn_addr = emit_fn(cname, lambda b, rn=reg_name, et=eq_tgt, ft=fc_tgt: (
            b.cmp(rn, HS_MODE).b(et, "eq")
             .cmp(rn, LC_MODE).b(et, "eq")
             .b(ft)
        ))
        patch_branch(ram, site, fc_tgt, fn_addr, f"hook 0x{site:x} -> {cname}")

    # =========================================================================
    # 8. Emit Unified HS + LC UI ARMv7 Bridges
    # =========================================================================
    # 8a. String height & line-info hooks (HS 0x200E..0x2014 & LC 0x2015..0x201B)
    a_ui_0000 = emit_fn("hslc_ui_0000", lambda b: (
        b.sub("r3", "r0", 0x2000)
         .sub("r2", "r3", 14).cmp("r2", 4).mov("r0", 36, "ls").bx("lr", "ls")
         .sub("r2", "r3", 21).cmp("r2", 4).mov("r0", 36, "ls").bx("lr", "ls")
         .b(0x00879000)
    ))
    patch_u32(ram, 0x03FD14B8, 0x00879000, a_ui_0000, "hook 0x03fd14b8 -> hslc_ui_0000")

    a_ui_0060 = emit_fn("hslc_ui_0060", lambda b: (
        b.sub("r3", "r0", 0x2000)
         .sub("r3", "r3", 14).cmp("r3", 13).b("prev", "hi")
         .mov("ip", "r2").mov32("r2", 0x00863020).ldr("r2", "r2", 0)
         .add("r2", "r2", 14 * 8).add_lsl("r2", "r2", "r3", 3)
         .cmp("r1", 0).ldrb("r2", "r2", 2, "ne").strb("r2", "r1", 0, "ne")
         # Normalize local index 0..6 within HS or LC group for height (0..4 -> 36, 5..6 -> 48)
         .cmp("r3", 7).sub("r3", "r3", 7, "hs")
         .cmp("r3", 5).mov("r2", 36, "lo").mov("r2", 48, "hs")
         .cmp("ip", 0).strh("r2", "ip", 0, "ne")
         .mov("r0", 1).bx("lr")
         .label("prev").b(0x00879060)
    ))
    patch_u32(ram, 0x03FCBE5C, 0x00879060, a_ui_0060, "hook 0x03fcbe5c -> hslc_ui_0060")

    # 8b. 7 short-string badge hooks (0x2014 -> HS_GFX_RAW, 0x201B -> LC_GFX_RAW)
    a_ui_0180 = emit_fn("hslc_ui_0180", lambda b: (
        b.sub("r3", "r4", 0x2000)
         .cmp("r3", 0x14).b("is_hs", "eq")
         .cmp("r3", 0x1B).b("is_lc", "eq")
         .b(0x00879180)
         .label("is_hs").mov32("r4", HS_GFX_RAW).jump_abs(0x03BF5D50)
         .label("is_lc").mov32("r4", LC_GFX_RAW).jump_abs(0x03BF5D50)
    ))
    patch_u32(ram, 0x03BF60A4, 0x00879180, a_ui_0180, "hook 0x03bf60a4 -> hslc_ui_0180")

    for uname, site, fc_tgt, reg_name in [
        ("hslc_ui_01c0", 0x03BF3200, 0x008791C0, "r4"),
        ("hslc_ui_0200", 0x03BF504C, 0x00879200, "r4"),
        ("hslc_ui_0240", 0x03BF538C, 0x00879240, "r4"),
        ("hslc_ui_0280", 0x03BF55F4, 0x00879280, "r4"),
        ("hslc_ui_02c0", 0x03FD1C04, 0x008792C0, "r5"),
        ("hslc_ui_0300", 0x03FD1CF4, 0x00879300, "r5"),
    ]:
        fn_addr = emit_fn(uname, lambda b, rn=reg_name, ft=fc_tgt: (
            b.sub("r3", rn, 0x2000)
             .cmp("r3", 0x14)
             .movw(rn, HS_GFX_RAW & 0xFFFF, "eq").movt(rn, HS_GFX_RAW >> 16, "eq")
             .b(ft, "eq")
             .cmp("r3", 0x1B)
             .movw(rn, LC_GFX_RAW & 0xFFFF, "eq").movt(rn, LC_GFX_RAW >> 16, "eq")
             .b(ft)
        ))
        patch_u32(ram, site, fc_tgt, fn_addr, f"hook 0x{site:x} -> {uname}")

    # 8c. RAW-conv struct byte <-> mode <-> UI value (HS: 1<->23<->21, LC: 17<->24<->22)
    a_ui_0400 = emit_fn("hslc_ui_0400", lambda b: (
        b.ldrsb("r2", "r4", 9)
         .cmp("r2", HS_RAW_BYTE).b("is_hs", "eq")
         .cmp("r2", LC_RAW_BYTE).b("is_lc", "eq")
         .b(0x00879400)
         .label("is_hs").mov32("r3", 0x03B9C258).mov("r2", HS_MODE).jump_abs(0x043621B4)
         .label("is_lc").mov32("r3", 0x03B9C258).mov("r2", LC_MODE).jump_abs(0x043621B4)
    ))
    patch_u32(ram, 0x043621B0, 0x00879400, a_ui_0400, "hook 0x043621b0 -> hslc_ui_0400")

    a_ui_0460 = emit_fn("hslc_ui_0460", lambda b: (
        b.cmp("r5", HS_RAW_UIVAL).mov("r2", HS_RAW_BYTE, "eq").b("store", "eq")
         .cmp("r5", LC_RAW_UIVAL).mov("r2", LC_RAW_BYTE, "eq").b("store", "eq")
         .b(0x00879460)
         .label("store")
         .mov32("r3", 0x01A45D44)
         .strb("r2", "r3", 9)
         .mov("r2", 0).strb("r2", "r3", 0x20)
         .b(0x0213F154)
    ))
    patch_u32(ram, 0x0213F144, 0x00879460, a_ui_0460, "hook 0x0213f144 -> hslc_ui_0460")

    a_ui_04c0 = emit_fn("hslc_ui_04c0", lambda b: (
        b.ldrsb("ip", "r3", 9)
         .cmp("ip", HS_RAW_BYTE).mov("r3", HS_RAW_UIVAL, "eq").str("r3", "fp", -0x28, "eq").b(0x0216B7AC, "eq")
         .cmp("ip", LC_RAW_BYTE).mov("r3", LC_RAW_UIVAL, "eq").str("r3", "fp", -0x28, "eq").b(0x0216B7AC, "eq")
         .b(0x008794C0)
    ))
    patch_u32(ram, 0x0216F308, 0x008794C0, a_ui_04c0, "hook 0x0216f308 -> hslc_ui_04c0")

    # 8d. Live-View OSD #1 (chained from end of FC 0x008795f4 before RA 0x00862c00)
    a_ui_0540 = emit_fn("hslc_ui_0540", lambda b: (
        b.push(["r0", "r1", "r2", "r3", "ip", "lr"]).mrs_apsr("ip").push(["r4", "ip"])
         .cmp("r2", 0).b("bracket", "ne")
         .cmp("sb", 0).b("prev", "ne")
         .mov("r0", "r8").b("chk_val")
         .label("bracket")
         .cmp("r2", 1).b("prev", "ne")
         .mov("r3", 0).ldr("r1", "fp", -0x2C).movw("r0", 0x451)
         .mov32("ip", 0x03FED1A8).blx("ip")
         .label("chk_val")
         .cmp("r0", HS_SETTING_VAL).b("draw_hs", "eq")
         .cmp("r0", LC_SETTING_VAL).b("draw_lc", "eq")
         .b("prev")
         .label("draw_lc")
         .pop(["r4", "ip"]).msr_apsr_f("ip").pop(["r0", "r1", "r2", "r3", "ip", "lr"])
         .mov("r3", 0x4F).str("r3", "sp", 8).str("r3", "sp", 4).str("r3", "sp", 0)
         .mov("r3", 0x26).mov("r2", "r3").mov("r1", 0x14).mov32("r0", lc_osd["osd_0540"])
         .b("call_draw")
         .label("draw_hs")
         .pop(["r4", "ip"]).msr_apsr_f("ip").pop(["r0", "r1", "r2", "r3", "ip", "lr"])
         .mov("r3", 0x4F).str("r3", "sp", 8).str("r3", "sp", 4).str("r3", "sp", 0)
         .mov("r3", 0x26).mov("r2", "r3").mov("r1", 0x14).mov32("r0", hs_osd["osd_0540"])
         .label("call_draw")
         .mov32("ip", 0x03C31A80).blx("ip")
         .strh("r7", "r0", 0x14).ldr("r2", "fp", -0x28).strh("r2", "r0", 0x16)
         .mov32("ip", 0x03BF6160).blx("ip")
         .jump_abs(0x03EBFF10)
         .label("prev")
         .pop(["r4", "ip"]).msr_apsr_f("ip").pop(["r0", "r1", "r2", "r3", "ip", "lr"])
         .b(0x00862C00)
    ))
    patch_branch(ram, 0x008795F4, 0x00862C00, a_ui_0540, "chain 0x008795f4 -> hslc_ui_0540")

    # 8e. Playback display-mode check helper (0, 17=RA, 18=FC, 19=HS, 20=LC)
    a_ui_0680 = emit_fn("hslc_ui_0680", lambda b: (
        b.push(["r4", "lr"])
         .mov("r0", 0).mov32("ip", 0x03C35464).blx("ip").cmp("r0", 0).b("done", "ne")
         .mov("r0", 17).mov32("ip", 0x03C35464).blx("ip").cmp("r0", 0).b("done", "ne")
         .mov("r0", 18).mov32("ip", 0x03C35464).blx("ip").cmp("r0", 0).b("done", "ne")
         .mov("r0", HS_DISP_IDX).mov32("ip", 0x03C35464).blx("ip").cmp("r0", 0).b("done", "ne")
         .mov("r0", LC_DISP_IDX).mov32("ip", 0x03C35464).blx("ip")
         .label("done").pop(["r4", "pc"])
    ))
    for site in (0x00879708, 0x00879728, 0x00879748, 0x00879768, 0x00879788, 0x008797A8):
        patch_branch(ram, site, 0x00879680, a_ui_0680, f"playback check 0x{site:x} -> hslc_ui_0680")

    # 8f. 6 Playback display hooks (disp_idx 19 -> HS, 20 -> LC)
    pb_specs = [
        ("hslc_ui_07c0", 0x03C9B004, 0x008797C0, hs_osd["pb_0"], lc_osd["pb_0"], 0x03C9B008),
        ("hslc_ui_0840", 0x03CA1384, 0x00879840, hs_osd["pb_1"], lc_osd["pb_1"], 0x03CA1388),
        ("hslc_ui_08c0", 0x03CA7160, 0x008798C0, hs_osd["pb_2"], lc_osd["pb_2"], 0x03CA7164),
        ("hslc_ui_0940", 0x03CAD1F4, 0x00879940, hs_osd["pb_3"], lc_osd["pb_3"], 0x03CAD1F8),
        ("hslc_ui_09c0", 0x03CB2C74, 0x008799C0, hs_osd["pb_4"], lc_osd["pb_4"], 0x03CB2C78),
        ("hslc_ui_0a40", 0x03CB9918, 0x00879A40, hs_osd["pb_5"], lc_osd["pb_5"], 0x03CB991C),
    ]
    for pname, site, fc_tgt, wa_hs, wa_lc, ret_lr in pb_specs:
        fn_addr = emit_fn(pname, lambda b, wh=wa_hs, wl=wa_lc, lr_v=ret_lr, ft=fc_tgt: (
            b.mov32("ip", 0x01A3380C).ldr("ip", "ip", 0).add("ip", "ip", 0x400)
             .ldrsb("ip", "ip", 0x49)
             .cmp("ip", HS_DISP_IDX).b("is_hs", "eq")
             .cmp("ip", LC_DISP_IDX).b("is_lc", "eq")
             .b(ft)
             .label("is_hs").mov32("r0", wh).mov32("lr", lr_v).jump_abs(0x03C31A80)
             .label("is_lc").mov32("r0", wl).mov32("lr", lr_v).jump_abs(0x03C31A80)
        ))
        patch_u32(ram, site, fc_tgt, fn_addr, f"hook 0x{site:x} -> {pname}")

    # 8g. Top Sub-LCD hooks (6 -> HS 0x158E, 25 -> LC 0x158F)
    a_sub_c00_hs = emit_fn("hslc_sub_c00_hs", lambda b: (
        b.mov32("r0", hs_osd["sublcd"]).strh("r6", "r0", 0x14).strh("r7", "r0", 0x16)
         .mov32("ip", 0x03BF6160).blx("ip").pop(["r4", "r5", "r6", "r7", "r8", "sb", "fp", "pc"])
    ))
    a_sub_c00_lc = emit_fn("hslc_sub_c00_lc", lambda b: (
        b.mov32("r0", lc_osd["sublcd"]).strh("r6", "r0", 0x14).strh("r7", "r0", 0x16)
         .mov32("ip", 0x03BF6160).blx("ip").pop(["r4", "r5", "r6", "r7", "r8", "sb", "fp", "pc"])
    ))
    a_sub_c40_hs = emit_fn("hslc_sub_c40_hs", lambda b: (
        b.mov32("r0", hs_osd["sublcd"])
         .ldr("ip", "fp", -0x30).strh("ip", "r0", 0x14).ldr("ip", "fp", -0x34).strh("ip", "r0", 0x16)
         .mov32("ip", 0x03BF6160).blx("ip").jump_abs(0x03FB3928)
    ))
    a_sub_c40_lc = emit_fn("hslc_sub_c40_lc", lambda b: (
        b.mov32("r0", lc_osd["sublcd"])
         .ldr("ip", "fp", -0x30).strh("ip", "r0", 0x14).ldr("ip", "fp", -0x34).strh("ip", "r0", 0x16)
         .mov32("ip", 0x03BF6160).blx("ip").jump_abs(0x03FB3928)
    ))
    a_ui_0b00 = emit_fn("hslc_ui_0b00", lambda b: (
        b.cmp("r2", 0).b("prev", "ne").cmp("r5", 0).b("prev", "ne")
         .cmp("r4", HS_SETTING_VAL).b(a_sub_c00_hs, "eq")
         .cmp("r4", LC_SETTING_VAL).b(a_sub_c00_lc, "eq")
         .label("prev").b(0x00879B00)
    ))
    a_ui_0b40 = emit_fn("hslc_ui_0b40", lambda b: (
        b.cmp("r0", HS_SETTING_VAL).b(a_sub_c00_hs, "eq")
         .cmp("r0", LC_SETTING_VAL).b(a_sub_c00_lc, "eq")
         .b(0x00879B40)
    ))
    a_ui_0b80 = emit_fn("hslc_ui_0b80", lambda b: (
        b.cmp("r3", 0).b("prev", "ne").cmp("r5", 0).b("prev", "ne")
         .cmp("r4", HS_SETTING_VAL).b(a_sub_c40_hs, "eq")
         .cmp("r4", LC_SETTING_VAL).b(a_sub_c40_lc, "eq")
         .label("prev").b(0x00879B80)
    ))
    a_ui_0bc0 = emit_fn("hslc_ui_0bc0", lambda b: (
        b.cmp("r0", HS_SETTING_VAL).b(a_sub_c40_hs, "eq")
         .cmp("r0", LC_SETTING_VAL).b(a_sub_c40_lc, "eq")
         .b(0x00879BC0)
    ))
    patch_u32(ram, 0x03FB2E50, 0x00879B00, a_ui_0b00, "hook 0x03fb2e50 -> hslc_ui_0b00")
    patch_u32(ram, 0x03FB327C, 0x00879B40, a_ui_0b40, "hook 0x03fb327c -> hslc_ui_0b40")
    patch_u32(ram, 0x03FB38CC, 0x00879B80, a_ui_0b80, "hook 0x03fb38cc -> hslc_ui_0b80")
    patch_u32(ram, 0x03FB3904, 0x00879BC0, a_ui_0bc0, "hook 0x03fb3904 -> hslc_ui_0bc0")

    # 8h. 7 Live-View OSD hooks (0x00879d00..0x0087a300 + 0x4c: 2->RA, 6->HS, 25->LC)
    for suffix, base in [
        ("0d00", 0x00879D00),
        ("0e00", 0x00879E00),
        ("0f00", 0x00879F00),
        ("1000", 0x0087A000),
        ("1100", 0x0087A100),
        ("1200", 0x0087A200),
        ("1300", 0x0087A300),
    ]:
        wh = hs_osd[f"osd_{suffix}"]
        wl = lc_osd[f"osd_{suffix}"]
        fn_addr = emit_fn(f"hslc_osd_{suffix}", lambda b, w_h=wh, w_l=wl, bs=base: (
            b.cmp("r0", 2).b(bs + 0x88, "eq")
             .cmp("r0", HS_SETTING_VAL).b("do_hs", "eq")
             .cmp("r0", LC_SETTING_VAL).b("do_lc", "eq")
             .b(bs + 0x54)
             .label("do_hs")
             .pop(["r4", "ip"]).msr_apsr_f("ip").pop(["r0", "r1", "r2", "r3", "ip", "lr"])
             .mov32("ip", w_h).b(bs + 0x9C)
             .label("do_lc")
             .pop(["r4", "ip"]).msr_apsr_f("ip").pop(["r0", "r1", "r2", "r3", "ip", "lr"])
             .mov32("ip", w_l).b(bs + 0x9C)
        ))
        expect_u32(ram, base + 0x50, encode_branch(base + 0x50, base + 0x88, c="eq"), f"osd_{suffix}+0x50 beq RA")
        expect_u32(ram, base + 0x54, 0xE8BD1010, f"osd_{suffix}+0x54 pop")
        patch_u32(ram, base + 0x4C, 0xE3500002, encode_branch(base + 0x4C, fn_addr), f"osd_{suffix}+0x4c -> hslc_osd_{suffix}")

    # 8i. V34 Film Simulation Title Banner + White Text Hook (0x00895000)
    a_ui_banner = emit_fn("hslc_ui_banner", lambda b: (
        b.cmp("r1", 14).mov32("r3", HS_GFX_BAN, "eq").b(0x0089502C, "eq")
         .cmp("r1", 21).mov32("r3", LC_GFX_BAN, "eq").b(0x0089502C, "eq")
         .b(0x008950A8)
    ))
    expect_u32(ram, 0x0089501C, 0xE3510007, "0x0089501c cmp r1, #7 (FC)")
    patch_u32(
        ram,
        0x00895020,
        encode_branch(0x00895020, 0x008950A8, c="ne"),
        encode_branch(0x00895020, a_ui_banner, c="ne"),
        "0x00895020 bne -> hslc_ui_banner",
    )

    # =========================================================================
    # 9. Final Structural Guard Checks & Repack
    # =========================================================================
    for a in range(0x00860000, CODE_BASE, 4):
        w = struct.unpack_from("<I", ram, a)[0]
        if w == encode_movw("r2", 0x3904) or w == encode_movw("ip", 0x39D0):
            raise RuntimeError(f"Stale GVFF/style table movw still present at 0x{a:08x}!")

    assert code_alloc.cursor <= CODE_LIMIT, f"Code overflow: 0x{code_alloc.cursor:08x} > 0x{CODE_LIMIT:08x}"
    assert data_alloc.cursor <= DATA_ALLOC_LIMIT

    init_out, boot_out, pack_info = PackedImage(REPO_ROOT).pack(init_bytes, bytes(ram))
    struct.pack_into(
        "<4I",
        init_out,
        cfg_off,
        pack_info["address"],
        pack_info["header"],
        pack_info["records"],
        pack_info["size"],
    )

    ffinit_path = out_dir / "FFINIT.BIN"
    ffboot_path = out_dir / "FFBOOT.BIN"
    zip_out_path = out_dir / "gfx100s-2.13-full-v34-hs-lc.zip"
    preview_path = out_dir / "hs_lc_icons_preview.png"
    manifest_path = out_dir / "hs_lc_manifest.json"

    ffinit_path.write_bytes(init_out)
    ffboot_path.write_bytes(boot_out)
    with zipfile.ZipFile(zip_out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FFINIT.BIN", bytes(init_out))
        zf.writestr("FFBOOT.BIN", bytes(boot_out))
    if write_preview:
        save_hs_lc_artwork_preview(fc_sub_bmp, preview_path)

    manifest = {
        "base_firmware": v34_zip.name,
        "slots": {
            "HS": {
                "title": "HASSELBLAD HNCS (HS Pure)",
                "lut_source": _rel_label(hs_lut_path),
                "lut_sha256": hashlib.sha256(hs_lut_bytes).hexdigest(),
                "setting_val": HS_SETTING_VAL,
                "mode": HS_MODE,
                "film_id": HS_FILM_ID,
                "lut_slot": HS_LUT_SLOT,
                "exif_id": HS_EXIF_ID,
                "exif_meta": HS_EXIF_META,
                "makernote_1401": f"0x{HS_MAKERNOTE:04x}",
                "disp_idx": HS_DISP_IDX,
                "raw_uival": HS_RAW_UIVAL,
                "raw_byte": HS_RAW_BYTE,
                "sublcd_id": f"0x{HS_SUBLCD_ID:04x}",
            },
            "LC": {
                "title": "LEICA OIL",
                "lut_source": _rel_label(lc_lut_path),
                "lut_sha256": hashlib.sha256(lc_lut_bytes).hexdigest(),
                "setting_val": LC_SETTING_VAL,
                "mode": LC_MODE,
                "film_id": LC_FILM_ID,
                "lut_slot": LC_LUT_SLOT,
                "exif_id": LC_EXIF_ID,
                "exif_meta": LC_EXIF_META,
                "makernote_1401": f"0x{LC_MAKERNOTE:04x}",
                "disp_idx": LC_DISP_IDX,
                "raw_uival": LC_RAW_UIVAL,
                "raw_byte": LC_RAW_BYTE,
                "sublcd_id": f"0x{LC_SUBLCD_ID:04x}",
            },
        },
        "allocations": {
            "code_start": f"0x{CODE_BASE:08x}",
            "code_end": f"0x{code_alloc.cursor:08x}",
            "code_bytes": code_alloc.cursor - CODE_BASE,
            "code_free_bytes": CODE_LIMIT - code_alloc.cursor,
            "hs_lut_addr": f"0x{HS_LUT_ADDR:08x}",
            "lc_lut_addr": f"0x{LC_LUT_ADDR:08x}",
            "data_start": f"0x{DATA_ALLOC_START:08x}",
            "data_end": f"0x{data_alloc.cursor:08x}",
            "data_bytes": data_alloc.cursor - DATA_ALLOC_START,
            "data_free_bytes": DATA_ALLOC_LIMIT - data_alloc.cursor,
        },
        "pack_info": pack_info,
        "outputs": {
            "FFINIT.BIN": {"bytes": len(init_out), "sha256": hashlib.sha256(init_out).hexdigest()},
            "FFBOOT.BIN": {
                "bytes": len(boot_out),
                "crc32": f"0x{zlib.crc32(boot_out):08x}",
                "sha256": hashlib.sha256(boot_out).hexdigest(),
            },
            "zip": zip_out_path.name,
        },
        "symbols": {k: f"0x{v:08x}" for k, v in sorted(symbols.items())},
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    m = build_v34_hs_lc()
    print(json.dumps(m["allocations"], indent=2))
    print(json.dumps(m["outputs"], indent=2))
