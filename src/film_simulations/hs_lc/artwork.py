"""Native GFX100S OpenVG (GVFF) vector artwork & 54x40 top sub-LCD bitmap generator for HS (Hasselblad HNCS).

Generates all 8 GVFF vector resources (0xFF002011..0xFF002018) and the 54x40 monochrome
top sub-LCD bitmap (0x158E) matching native Fujifilm GFX100S styling and dimensions.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

# OpenVG command opcodes used in Fujifilm GVFF resources
VG_CLOSE_PATH = 0x00
VG_MOVE_TO_ABS = 0x02
VG_LINE_TO_ABS = 0x04
VG_QUAD_TO_ABS = 0x0A
VG_CUBIC_TO_ABS = 0x0C

# OpenVG paint/path constants
VG_PAINT_TYPE_COLOR = 0x00001B00
VG_FILL_EVEN_ODD = 0x00001901
VG_JOIN_MITER = 0x00001800
VG_CAP_BUTT = 0x00001700
VG_MODE_FILL = 2
VG_MODE_STROKE = 3


@dataclass
class GvffPath:
    mode: int            # 2 = fill, 3 = stroke
    paint_idx: int       # index into paints list
    cmds: List[int]
    coords: List[float]  # flat x, y, ... in GVFF coords (x in [0..W], y in [-H..0])
    stroke_width: float = 1.0
    fill_rule: int = VG_FILL_EVEN_ODD
    alt_paint_idx: int | None = None  # w3 fill-paint reference on stroke paths (matches FC)


def encode_gvff(
    width: float,
    height: float,
    paints: Sequence[Tuple[float, float, float, float]],
    paths: Sequence[GvffPath],
) -> bytes:
    """Encode paints and paths into exact Fujifilm GFX100S GVFF binary format."""
    buf = bytearray()
    # 56-byte GVFF header (matches 0x0087a800..0x00883900 verbatim)
    buf.extend(b"GVFF")
    buf.extend(struct.pack("<I", 0))                # +04 flags/reserved
    buf.extend(struct.pack("<I", 0x00010002))       # +08 version
    buf.extend(struct.pack("<I", 0))                # +12 reserved
    buf.extend(struct.pack("<I", 56))               # +16 header size
    buf.extend(struct.pack("<2I", len(paths), len(paints)))  # +20 paths, +24 paints
    buf.extend(struct.pack("<5I", 0, 0, 0, 0, 0))   # +28..47 reserved
    buf.extend(struct.pack("<2f", float(width), -float(height)))  # +48 W, +52 -H
    assert len(buf) == 56

    # 36-byte paint entries
    for r, g, b, a in paints:
        buf.extend(
            struct.pack(
                "<2I4f3I",
                0,
                VG_PAINT_TYPE_COLOR,
                float(r),
                float(g),
                float(b),
                float(a),
                0,
                0xBAD00000,
                0,
            )
        )

    # Path blocks (52-byte header + padded cmd bytes + float coords)
    for p in paths:
        count = len(p.cmds)
        coord_bytes = len(p.coords) * 4
        # Verify command byte coordinate count matches coords length
        expected_floats = 0
        for c in p.cmds:
            op = c & 0xFE
            if op == 0x00:
                pass
            elif op in (0x02, 0x04):
                expected_floats += 2
            elif op in (0x06, 0x08):
                expected_floats += 1
            elif op == 0x0A:
                expected_floats += 4
            elif op == 0x0C:
                expected_floats += 6
            else:
                raise ValueError(f"Unsupported OpenVG cmd 0x{c:02x}")
        if expected_floats != len(p.coords):
            raise ValueError(
                f"GVFF coord count mismatch: cmds need {expected_floats}, got {len(p.coords)}"
            )
        # Note Fujifilm alignment rule (from film_art.py):
        #   start = offset + 56 + (count // 4) * 4
        # Cmd bytes start at offset + 52, so padded cmd region length is 4 + (count // 4) * 4 bytes!
        padded_cmd_len = 4 + (count // 4) * 4
        assert padded_cmd_len >= count
        cmd_blob = bytes(p.cmds) + b"\x00" * (padded_cmd_len - count)
        # Path 52-byte header (13 u32s):
        # w0=mode (2 fill, 3 stroke), w1=0, w2=1, w3=paint_idx_alt (fill paint if stroke, else paint_idx),
        # w4=paint_idx, w5=0x29a, w6=fill_rule, w7=join, w8=cap, w9=stroke_w(f), w10=miter(10.0f),
        # w11=count, w12=coord_bytes
        buf.extend(
            struct.pack(
                "<9I2f2I",
                p.mode,
                0,
                1,
                p.paint_idx if p.alt_paint_idx is None else p.alt_paint_idx,
                p.paint_idx,
                0x0000029A,
                p.fill_rule,
                VG_JOIN_MITER,
                VG_CAP_BUTT,
                float(p.stroke_width),
                10.0,
                count,
                coord_bytes,
            )
        )
        buf.extend(cmd_blob)
        buf.extend(struct.pack(f"<{len(p.coords)}f", *(float(v) for v in p.coords)))

    # Pad total GVFF blob to 4-byte alignment
    if len(buf) % 4:
        buf.extend(b"\x00" * (4 - (len(buf) % 4)))
    return bytes(buf)


def poly_subpath(points: Sequence[Tuple[float, float]]) -> Tuple[List[int], List[float]]:
    """Convert a closed polygon [(x, y), ...] (screen Y-down or GVFF Y-up) into GVFF cmds/coords."""
    cmds = [VG_MOVE_TO_ABS] + [VG_LINE_TO_ABS] * (len(points) - 1) + [VG_CLOSE_PATH]
    coords: List[float] = []
    for x, y in points:
        coords.extend((float(x), float(y)))
    return cmds, coords


def combine_subpaths(
    subpaths: Sequence[Sequence[Tuple[float, float]]],
) -> Tuple[List[int], List[float]]:
    cmds: List[int] = []
    coords: List[float] = []
    for pts in subpaths:
        c, xy = poly_subpath(pts)
        cmds.extend(c)
        coords.extend(xy)
    return cmds, coords


def signed_area(pts: Sequence[Tuple[float, float]]) -> float:
    """Shoelace signed area in GVFF coordinates (x right, y up/negative-down)."""
    n = len(pts)
    return 0.5 * sum(
        pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1]
        for i in range(n)
    )


def orient_polygon(
    pts: Sequence[Tuple[float, float]], *, want_negative: bool
) -> List[Tuple[float, float]]:
    """Enforce exact winding polarity so BOTH VG_NON_ZERO (real GFX100S GPU) and VG_EVEN_ODD match.

    Matches native Fujifilm / V34 FC GVFF convention:
      - Solid outer contours: signed_area < 0 (want_negative=True, e.g. FC outer = -864.0)
      - Cutout holes:         signed_area > 0 (want_negative=False, e.g. FC 'F'=+82.2, 'C'=+61.4, notches=+6.0)
    """
    area = signed_area(pts)
    if (want_negative and area > 0.0) or (not want_negative and area < 0.0):
        return list(reversed(pts))
    return list(pts)


def rect_pts(x0: float, y0: float, x1: float, y1: float) -> List[Tuple[float, float]]:
    """Axis-aligned rectangle in GVFF coordinates (y negative, oriented area < 0)."""
    return orient_polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], want_negative=True)


# ---------------------------------------------------------------------------
# Clean geometric vector glyphs defined on unit grid x in [0..1], y in [0..1] (y=0 top, y=1 bottom)
# Each glyph returns a list of closed polygons (can include holes via even-odd fill).
# ---------------------------------------------------------------------------

def glyph_H(stroke: float = 0.24) -> List[List[Tuple[float, float]]]:
    s = stroke
    ym0 = 0.5 - s * 0.48
    ym1 = 0.5 + s * 0.48
    # Single clean 12-vertex H polygon (no overlapping rectangles -> clean stroke & even-odd cutout!)
    return [[
        (0.0, 0.0), (s, 0.0), (s, ym0), (1.0 - s, ym0), (1.0 - s, 0.0), (1.0, 0.0),
        (1.0, 1.0), (1.0 - s, 1.0), (1.0 - s, ym1), (s, ym1), (s, 1.0), (0.0, 1.0),
    ]]


def glyph_S(stroke: float = 0.22) -> List[List[Tuple[float, float]]]:
    """Crisp geometric sans-serif 'S' polygon with chamfered corners (reads super sharply at small sizes)."""
    # Constructed as a clean single closed contour tracing outer then inner edges of S
    t = stroke
    c = 0.14  # corner chamfer
    mid_top = 0.50 - t * 0.45
    mid_bot = 0.50 + t * 0.45
    # Upper-right opening ends at y = 0.28, lower-left opening ends at y = 0.72
    pts = [
        # Start top-right terminal (outer)
        (0.96, 0.25),
        (0.96, c),
        (1.0 - c, 0.0),
        (c, 0.0),
        (0.0, c),
        (0.0, mid_bot - c * 0.8),
        (c * 0.9, mid_bot),
        # Center bridge to right side
        (1.0 - t, mid_bot),
        (1.0 - t, 1.0 - t),
        (t, 1.0 - t),
        (t, 0.73),
        # Lower-left terminal
        (0.0, 0.73),
        (0.0, 1.0 - c),
        (c, 1.0),
        (1.0 - c, 1.0),
        (1.0, 1.0 - c),
        (1.0, mid_top + c * 0.8),
        (1.0 - c * 0.9, mid_top),
        # Center bridge to left side
        (t, mid_top),
        (t, t),
        (1.0 - t, t),
        (1.0 - t, 0.25),
    ]
    return [pts]


def glyph_A(stroke: float = 0.20) -> List[List[Tuple[float, float]]]:
    s = stroke
    outer = [
        (0.5 - s * 0.55, 0.0), (0.5 + s * 0.55, 0.0),
        (1.0, 1.0), (1.0 - s * 1.05, 1.0),
        (0.78, 0.73), (0.22, 0.73),
        (s * 1.05, 1.0), (0.0, 1.0),
    ]
    hole = [
        (0.5, 0.22), (0.70, 0.57), (0.30, 0.57),
    ]
    return [outer, hole]


def glyph_E(stroke: float = 0.20) -> List[List[Tuple[float, float]]]:
    s = stroke
    ym0, ym1 = 0.5 - s * 0.45, 0.5 + s * 0.45
    return [[
        (0.0, 0.0), (1.0, 0.0), (1.0, s), (s, s), (s, ym0),
        (0.86, ym0), (0.86, ym1), (s, ym1), (s, 1.0 - s),
        (1.0, 1.0 - s), (1.0, 1.0), (0.0, 1.0),
    ]]


def glyph_L(stroke: float = 0.21) -> List[List[Tuple[float, float]]]:
    s = stroke
    return [[
        (0.0, 0.0), (s, 0.0), (s, 1.0 - s), (1.0, 1.0 - s), (1.0, 1.0), (0.0, 1.0),
    ]]


def glyph_B(stroke: float = 0.20) -> List[List[Tuple[float, float]]]:
    s = stroke
    c = 0.12
    outer = [
        (0.0, 0.0), (0.82, 0.0), (0.94, c), (0.94, 0.40), (0.82, 0.48),
        (0.98, 0.56), (0.98, 1.0 - c), (0.84, 1.0), (0.0, 1.0),
    ]
    h1 = [(s, s * 0.85), (0.72, s * 0.85), (0.76, 0.22), (0.76, 0.36), (0.70, 0.42), (s, 0.42)]
    h2 = [(s, 0.56), (0.76, 0.56), (0.80, 0.64), (0.80, 0.78), (0.74, 1.0 - s * 0.85), (s, 1.0 - s * 0.85)]
    return [outer, h1, h2]


def glyph_D(stroke: float = 0.20) -> List[List[Tuple[float, float]]]:
    s = stroke
    c = 0.18
    outer = [
        (0.0, 0.0), (0.72, 0.0), (1.0, c + 0.08), (1.0, 1.0 - c - 0.08), (0.72, 1.0), (0.0, 1.0),
    ]
    hole = [
        (s, s * 0.9), (0.65, s * 0.9), (1.0 - s, 0.28), (1.0 - s, 0.72), (0.65, 1.0 - s * 0.9), (s, 1.0 - s * 0.9),
    ]
    return [outer, hole]


def glyph_N(stroke: float = 0.20) -> List[List[Tuple[float, float]]]:
    s = stroke
    return [[
        (0.0, 0.0), (s * 1.15, 0.0), (1.0 - s, 0.68), (1.0 - s, 0.0), (1.0, 0.0),
        (1.0, 1.0), (1.0 - s * 1.15, 1.0), (s, 0.32), (s, 1.0), (0.0, 1.0),
    ]]


def glyph_C(stroke: float = 0.21) -> List[List[Tuple[float, float]]]:
    s = stroke
    c = 0.18
    return [[
        (0.98, 0.26), (0.98, c), (1.0 - c, 0.0), (c, 0.0), (0.0, c),
        (0.0, 1.0 - c), (c, 1.0), (1.0 - c, 1.0), (0.98, 1.0 - c), (0.98, 0.74),
        (1.0 - s, 0.74), (1.0 - s, 1.0 - s), (s, 1.0 - s), (s, s),
        (1.0 - s, s), (1.0 - s, 0.26),
    ]]


def glyph_1(stroke: float = 0.28) -> List[List[Tuple[float, float]]]:
    s = stroke
    return [[
        (0.32, 0.0), (0.32 + s, 0.0), (0.32 + s, 1.0), (0.32, 1.0),
        (0.32, 0.20), (0.10, 0.28), (0.10, 0.14),
    ]]


def glyph_4(stroke: float = 0.22) -> List[List[Tuple[float, float]]]:
    s = stroke
    outer = [
        (0.56, 0.0), (0.56 + s, 0.0), (0.56 + s, 0.62), (0.96, 0.62),
        (0.96, 0.62 + s * 0.9), (0.56 + s, 0.62 + s * 0.9), (0.56 + s, 1.0),
        (0.56, 1.0), (0.56, 0.62 + s * 0.9), (0.04, 0.62 + s * 0.9), (0.04, 0.56),
    ]
    hole = [(0.56, 0.24), (0.24, 0.62), (0.56, 0.62)]
    return [outer, hole]


def glyph_I(stroke: float = 0.26) -> List[List[Tuple[float, float]]]:
    s = stroke
    x0 = 0.5 - s * 0.5
    x1 = 0.5 + s * 0.5
    return [[(x0, 0.0), (x1, 0.0), (x1, 1.0), (x0, 1.0)]]


def glyph_O(stroke: float = 0.22) -> List[List[Tuple[float, float]]]:
    s = stroke
    c = 0.20
    ci = max(0.08, c * 0.65)
    outer = [
        (c, 0.0), (1.0 - c, 0.0), (1.0, c), (1.0, 1.0 - c),
        (1.0 - c, 1.0), (c, 1.0), (0.0, 1.0 - c), (0.0, c),
    ]
    hole = [
        (s + ci, s), (1.0 - s - ci, s), (1.0 - s, s + ci), (1.0 - s, 1.0 - s - ci),
        (1.0 - s - ci, 1.0 - s), (s + ci, 1.0 - s), (s, 1.0 - s - ci), (s, s + ci),
    ]
    return [outer, hole]


def glyph_5(stroke: float = 0.22) -> List[List[Tuple[float, float]]]:
    s = stroke
    c = 0.14
    mid_top = 0.39
    mid_bot = mid_top + s * 0.90
    return [[
        (0.06, 0.0), (0.94, 0.0), (0.94, s * 0.92), (0.06 + s, s * 0.92),
        (0.06 + s, mid_top), (1.0 - c, mid_top), (1.0, mid_top + c), (1.0, 1.0 - c),
        (1.0 - c, 1.0), (c, 1.0), (0.0, 1.0 - c), (0.0, 0.74),
        (s, 0.74), (s, 1.0 - s * 0.92), (1.0 - s, 1.0 - s * 0.92), (1.0 - s, mid_bot),
        (0.06, mid_bot),
    ]]


GLYPH_BUILDERS = {
    "H": glyph_H,
    "S": glyph_S,
    "A": glyph_A,
    "E": glyph_E,
    "L": glyph_L,
    "B": glyph_B,
    "D": glyph_D,
    "N": glyph_N,
    "C": glyph_C,
    "I": glyph_I,
    "O": glyph_O,
    "1": glyph_1,
    "4": glyph_4,
    "5": glyph_5,
}


def place_glyph(
    ch: str,
    x: float,
    y_top: float,
    w: float,
    h: float,
    stroke: float = 0.22,
    *,
    cutout: bool = False,
) -> List[List[Tuple[float, float]]]:
    """Place a glyph in GVFF coords where y_top is negative (e.g. -10) and glyph goes DOWN to y_top - h.

    Enforces exact non-zero winding polarity:
      - Positive text (cutout=False): outer contour area < 0, inner counter holes (A/B/D/4) area > 0.
      - Cutout hole inside a solid badge (cutout=True): outer letter cutout area > 0 (opposite to badge < 0).
    """
    if ch == " ":
        return []
    polys = GLYPH_BUILDERS[ch](stroke)
    out = []
    for idx, poly in enumerate(polys):
        mapped = [(x + px * w, y_top - py * h) for px, py in poly]
        # Outer contour is idx==0; inner holes are idx>=1
        want_neg = (idx != 0) if cutout else (idx == 0)
        out.append(orient_polygon(mapped, want_negative=want_neg))
    return out


def place_text(
    text: str,
    x: float,
    y_top: float,
    char_w: float,
    char_h: float,
    gap: float,
    stroke: float = 0.21,
) -> List[List[Tuple[float, float]]]:
    polys: List[List[Tuple[float, float]]] = []
    cx = x
    for ch in text:
        if ch == " ":
            cx += char_w * 0.55 + gap
            continue
        w = char_w * (0.72 if ch == "1" else 1.0)
        polys.extend(place_glyph(ch, cx, y_top, w, char_h, stroke=stroke))
        cx += w + gap
    return polys


# ---------------------------------------------------------------------------
# Film-cartridge badge builder (matches native RA & FC 36x36 / 80x48 / 60x30 / 50x48)
# ---------------------------------------------------------------------------

def make_cartridge_badge_gvff(
    canvas_w: float,
    canvas_h: float,
    bx0: float,
    by_top: float,   # e.g. -3.0 (top edge of cartridge, closer to 0)
    bx1: float,
    by_bot: float,   # e.g. -29.0 (bottom edge of cartridge, more negative)
    stroke_w: float = 0.75,
    letters: Tuple[str, str] = ("H", "S"),
) -> bytes:
    """Build native Fujifilm film-cartridge icon with knocked-out 2-letter code (HS / LC)."""
    bw = bx1 - bx0
    bh = by_top - by_bot  # positive height (e.g. 26.0)
    step_y = by_top - bh * (4.0 / 26.0)
    mid_x = bx0 + bw * 0.50
    outer = orient_polygon(
        [
            (bx0, step_y),
            (mid_x, step_y),
            (mid_x, by_top),
            (bx1, by_top),
            (bx1, by_bot),
            (bx0, by_bot),
        ],
        want_negative=True,
    )
    # 3 top-right perforation notches (oriented area > 0, opposite to outer < 0, matching FC!)
    subpaths: List[List[Tuple[float, float]]] = [outer]
    notch_y0 = by_top
    notch_y1 = by_top - bh * (3.2 / 26.0)
    for k in range(3):
        nx0 = bx0 + bw * (0.565 + k * 0.125)
        nx1 = nx0 + bw * 0.065
        subpaths.append(orient_polygon(rect_pts(nx0, notch_y0, nx1, notch_y1), want_negative=False))

    # Knocked-out letters inside the cartridge body (cutout=True -> area > 0 so BOTH
    # VG_NON_ZERO on real GFX100S GPU silicon and VG_EVEN_ODD cut them out crisply!)
    let_top = by_top - bh * (7.3 / 26.0)
    let_h = bh * (14.8 / 26.0)
    let_w = bw * (12.2 / 36.0)
    gap = bw * (3.2 / 36.0)
    start_x = bx0 + (bw - (2 * let_w + gap)) * 0.5
    s0 = 0.25 if letters[0] == "H" else 0.23
    s1 = 0.23
    subpaths.extend(place_glyph(letters[0], start_x, let_top, let_w, let_h, stroke=s0, cutout=True))
    subpaths.extend(place_glyph(letters[1], start_x + let_w + gap, let_top, let_w, let_h, stroke=s1, cutout=True))

    cmds, coords = combine_subpaths(subpaths)
    paints = [
        (1.0, 0.0, 0.0, 1.0),  # paint 0 (unused, matches FC layout)
        (0.0, 0.0, 0.0, 1.0),  # paint 1 black stroke
        (1.0, 1.0, 1.0, 1.0),  # paint 2 white fill
    ]
    paths = [
        GvffPath(mode=VG_MODE_FILL, paint_idx=2, cmds=cmds, coords=coords, stroke_width=1.0),
        GvffPath(mode=VG_MODE_STROKE, paint_idx=1, cmds=cmds, coords=coords, stroke_width=stroke_w, alt_paint_idx=2),
    ]
    return encode_gvff(canvas_w, canvas_h, paints, paths)


def make_text_banner_gvff(
    canvas_w: float,
    canvas_h: float,
    text: str,
    char_h: float,
    char_w: float,
    gap: float,
    stroke: float = 0.20,
    color: Tuple[float, float, float, float] = (0.98, 0.98, 0.98, 1.0),
    align_left: float | None = None,
) -> bytes:
    # Measure width
    total_w = 0.0
    for i, ch in enumerate(text):
        if ch == " ":
            total_w += char_w * 0.55
        else:
            total_w += char_w * (0.72 if ch == "1" else 1.0)
        if i + 1 < len(text):
            total_w += gap
    x0 = align_left if align_left is not None else (canvas_w - total_w) * 0.5
    y_top = -((canvas_h - char_h) * 0.5)
    polys = place_text(text, x0, y_top, char_w, char_h, gap, stroke=stroke)
    cmds, coords = combine_subpaths(polys)
    return encode_gvff(
        canvas_w,
        canvas_h,
        paints=[color],
        paths=[GvffPath(mode=VG_MODE_FILL, paint_idx=0, cmds=cmds, coords=coords)],
    )


def make_hs_banner_350x68_gvff() -> bytes:
    """350x68 title banner (Hasselblad obsidian + iconic Hasselblad orange + silver accent)."""
    paints = [
        (0.08, 0.09, 0.11, 1.0),    # 0 deep obsidian
        (0.95, 0.40, 0.13, 1.0),    # 1 Hasselblad orange #F26522
        (0.82, 0.84, 0.87, 1.0),    # 2 brushed silver
        (0.976, 0.976, 0.976, 1.0), # 3 stock-safe white (avoids GFX100S #FFFFFF skip quirk)
    ]
    paths = [
        GvffPath(VG_MODE_FILL, 0, *poly_subpath(rect_pts(0, 0, 350, -68)), alt_paint_idx=0),
        GvffPath(VG_MODE_FILL, 1, *poly_subpath(rect_pts(0, 0, 350, -7)), alt_paint_idx=0),
        GvffPath(VG_MODE_FILL, 2, *poly_subpath(rect_pts(0, -62, 350, -68)), alt_paint_idx=0),
        GvffPath(VG_MODE_FILL, 3, *poly_subpath(rect_pts(0, 0, 14, -7)), alt_paint_idx=0),
    ]
    return encode_gvff(350, 68, paints, paths)


def make_hs_card_160x160_gvff() -> bytes:
    """160x160 Film Simulation Q Info Card for Hasselblad HNCS.

    GFX100S draws the page number (13/15) in the top-right header, not over the card, so we use
    the full obsidian emblem area with stock-safe white (0.976, 0.976, 0.976, 1.0) and w3=0.
    """
    paints = [
        (0.09, 0.10, 0.12, 1.0),    # 0 matte Hasselblad obsidian #17191F
        (0.15, 0.16, 0.19, 1.0),    # 1 charcoal slate panel #262930
        (0.95, 0.40, 0.13, 1.0),    # 2 signature Hasselblad orange #F26522
        (0.84, 0.86, 0.89, 1.0),    # 3 anodized silver #D6DBE3
        (0.976, 0.976, 0.976, 1.0), # 4 stock-safe bright white (249/255)
        (0.76, 0.62, 0.34, 1.0),    # 5 warm Scandinavian brass accent
    ]
    paths: List[GvffPath] = []
    # Full matte obsidian card background
    paths.append(GvffPath(VG_MODE_FILL, 0, *poly_subpath(rect_pts(0, 0, 160, -160)), alt_paint_idx=0))
    # Lower subtle charcoal band
    paths.append(GvffPath(VG_MODE_FILL, 1, *poly_subpath(rect_pts(0, -108, 160, -160)), alt_paint_idx=0))
    # Iconic Hasselblad orange horizon accent bar + crisp silver hairline
    paths.append(GvffPath(VG_MODE_FILL, 2, *poly_subpath(rect_pts(0, -100, 160, -108)), alt_paint_idx=0))
    paths.append(GvffPath(VG_MODE_FILL, 3, *poly_subpath(rect_pts(0, -108, 160, -110.5)), alt_paint_idx=0))
    # Subtle top-right Scandinavian brass viewfinder crop marks
    paths.append(GvffPath(VG_MODE_FILL, 5, *poly_subpath(rect_pts(132, -12, 148, -15)), alt_paint_idx=0))
    paths.append(GvffPath(VG_MODE_FILL, 5, *poly_subpath(rect_pts(145, -12, 148, -28)), alt_paint_idx=0))

    # Large bold 'HNCS' centerpiece in stock-safe white (balanced on upper obsidian panel)
    hncs_polys = place_text("HNCS", 18.0, -52.0, char_w=26.0, char_h=36.0, gap=6.5, stroke=0.22)
    paths.append(GvffPath(VG_MODE_FILL, 4, *combine_subpaths(hncs_polys), alt_paint_idx=0))

    # Clean 'HASSELBLAD' subtitle in brushed silver (y: -124 down to -142)
    hb_polys = place_text("HASSELBLAD", 12.0, -124.0, char_w=11.0, char_h=17.0, gap=2.8, stroke=0.21)
    paths.append(GvffPath(VG_MODE_FILL, 3, *combine_subpaths(hb_polys), alt_paint_idx=0))

    # Orange dot accent top-right (Hasselblad shutter button motif)
    cx, cy, rad = 120.0, -26.0, 9.5
    circle = orient_polygon(
        [
            (cx + rad * math.cos(2 * math.pi * k / 16), cy + rad * math.sin(2 * math.pi * k / 16))
            for k in range(16)
        ],
        want_negative=True,
    )
    paths.append(GvffPath(VG_MODE_FILL, 2, *poly_subpath(circle), alt_paint_idx=0))

    return encode_gvff(160, 160, paints, paths)


def make_lc_banner_350x68_gvff() -> bytes:
    """350x68 title banner for Leica Oil (deep matte obsidian + Leica crimson red + silver hairline)."""
    paints = [
        (0.07, 0.08, 0.10, 1.0),    # 0 deep obsidian
        (0.83, 0.11, 0.14, 1.0),    # 1 Leica crimson red
        (0.82, 0.84, 0.87, 1.0),    # 2 brushed silver
        (0.976, 0.976, 0.976, 1.0), # 3 stock-safe white (avoids GFX100S #FFFFFF skip quirk)
    ]
    paths = [
        GvffPath(VG_MODE_FILL, 0, *poly_subpath(rect_pts(0, 0, 350, -68)), alt_paint_idx=0),
        GvffPath(VG_MODE_FILL, 1, *poly_subpath(rect_pts(0, 0, 350, -7)), alt_paint_idx=0),
        GvffPath(VG_MODE_FILL, 2, *poly_subpath(rect_pts(0, -62, 350, -68)), alt_paint_idx=0),
        GvffPath(VG_MODE_FILL, 3, *poly_subpath(rect_pts(0, 0, 14, -7)), alt_paint_idx=0),
    ]
    return encode_gvff(350, 68, paints, paths)


def make_lc_card_160x160_gvff() -> bytes:
    """160x160 Film Simulation Q Info Card for Leica Oil (LC).

    GFX100S draws the page number (14/15) in the top-right header, not over the card, so we use
    the full obsidian emblem area with stock-safe white (0.976, 0.976, 0.976, 1.0) and w3=0.
    """
    paints = [
        (0.08, 0.09, 0.11, 1.0),    # 0 matte obsidian
        (0.14, 0.15, 0.18, 1.0),    # 1 charcoal slate band
        (0.83, 0.11, 0.14, 1.0),    # 2 iconic Leica crimson red
        (0.84, 0.86, 0.89, 1.0),    # 3 anodized silver
        (0.976, 0.976, 0.976, 1.0), # 4 stock-safe bright white (249/255)
        (0.76, 0.62, 0.34, 1.0),    # 5 subtle brass accent
    ]
    paths: List[GvffPath] = []
    paths.append(GvffPath(VG_MODE_FILL, 0, *poly_subpath(rect_pts(0, 0, 160, -160)), alt_paint_idx=0))
    paths.append(GvffPath(VG_MODE_FILL, 1, *poly_subpath(rect_pts(0, -108, 160, -160)), alt_paint_idx=0))
    paths.append(GvffPath(VG_MODE_FILL, 2, *poly_subpath(rect_pts(0, -100, 160, -108)), alt_paint_idx=0))
    paths.append(GvffPath(VG_MODE_FILL, 3, *poly_subpath(rect_pts(0, -108, 160, -110.5)), alt_paint_idx=0))
    # Top-right viewfinder crop marks
    paths.append(GvffPath(VG_MODE_FILL, 5, *poly_subpath(rect_pts(132, -12, 148, -15)), alt_paint_idx=0))
    paths.append(GvffPath(VG_MODE_FILL, 5, *poly_subpath(rect_pts(145, -12, 148, -28)), alt_paint_idx=0))

    # Bold centered 'LC' centerpiece in stock-safe white (balanced on upper obsidian panel)
    lc_polys = place_text("LC", 42.0, -50.0, char_w=33.0, char_h=38.0, gap=10.0, stroke=0.22)
    paths.append(GvffPath(VG_MODE_FILL, 4, *combine_subpaths(lc_polys), alt_paint_idx=0))

    # Clean 'LEICA OIL' subtitle in brushed silver
    sub_polys = place_text("LEICA OIL", 18.0, -124.0, char_w=11.0, char_h=17.0, gap=3.0, stroke=0.21)
    paths.append(GvffPath(VG_MODE_FILL, 3, *combine_subpaths(sub_polys), alt_paint_idx=0))

    # Iconic Leica red dot motif (strict negative winding)
    cx, cy, rad = 120.0, -26.0, 9.5
    circle = orient_polygon(
        [
            (cx + rad * math.cos(2 * math.pi * k / 16), cy + rad * math.sin(2 * math.pi * k / 16))
            for k in range(16)
        ],
        want_negative=True,
    )
    paths.append(GvffPath(VG_MODE_FILL, 2, *poly_subpath(circle), alt_paint_idx=0))

    return encode_gvff(160, 160, paints, paths)


def build_all_lc_gvff() -> Dict[str, Tuple[int, int, bytes]]:
    """Build all 8 GVFF vector resources for LC Leica Oil (0xFF002019..0xFF002020)."""
    return {
        # 0xFF002019: 36x36 small badge (matches RA/FC/HS)
        "small_36x36": (
            36, 36,
            make_cartridge_badge_gvff(36, 36, 0.0, -3.0, 36.0, -29.0, stroke_w=0.75, letters=("L", "C")),
        ),
        # 0xFF00201A: 80x48 Q-menu badge (pre-fitted to RA/Provia 116x71 visual footprint)
        "quick_80x48": (
            80, 48,
            make_cartridge_badge_gvff(80, 48, 3.5, -2.0, 76.5, -46.0, stroke_w=1.2, letters=("L", "C")),
        ),
        # 0xFF00201B: 150x42 bracketing banner text
        "bkt_150x42": (
            150, 42,
            make_text_banner_gvff(150, 42, "LEICA OIL", char_h=17.5, char_w=11.8, gap=2.9, stroke=0.21, align_left=5.0),
        ),
        # 0xFF00201C: 60x30 playback wide-bar badge
        "pb_60x30": (
            60, 30,
            make_cartridge_badge_gvff(60, 30, 12.0, -2.0, 48.0, -28.0, stroke_w=0.75, letters=("L", "C")),
        ),
        # 0xFF00201D: 350x68 title banner
        "banner_350x68": (
            350, 68,
            make_lc_banner_350x68_gvff(),
        ),
        # 0xFF00201E: 160x160 film simulation preview card
        "card_160x160": (
            160, 160,
            make_lc_card_160x160_gvff(),
        ),
        # 0xFF00201F: 60x30 page number "15" (for ACROS after HS=13, LC=14)
        "page15_60x30": (
            60, 30,
            make_text_banner_gvff(60, 30, "15", char_h=24.0, char_w=15.0, gap=2.5, stroke=0.26, align_left=2.0),
        ),
        # 0xFF002020: 50x48 RAW-conv / Custom badge
        "raw_50x48": (
            50, 48,
            make_cartridge_badge_gvff(50, 48, 7.0, -9.0, 43.0, -35.0, stroke_w=0.75, letters=("L", "C")),
        ),
    }


def build_all_hs_gvff() -> Dict[str, Tuple[int, int, bytes]]:
    """Build all 8 GVFF vector resources for HS (0xFF002011..0xFF002018)."""
    return {
        # 0xFF002011: 36x36 small badge (matches FC 0xFF002008: x=0..36, y=-3..-29)
        "small_36x36": (
            36, 36,
            make_cartridge_badge_gvff(36, 36, 0.0, -3.0, 36.0, -29.0, stroke_w=0.75),
        ),
        # 0xFF002012: 80x48 Q-menu badge (pre-fitted to RA/Provia 116x71 visual footprint: x=3.5..76.5, y=-2..-46!)
        "quick_80x48": (
            80, 48,
            make_cartridge_badge_gvff(80, 48, 3.5, -2.0, 76.5, -46.0, stroke_w=1.2),
        ),
        # 0xFF002013: 150x42 bracketing banner text (fills width like FORTE CHROME)
        "bkt_150x42": (
            150, 42,
            make_text_banner_gvff(150, 42, "HASSELBLAD", char_h=16.5, char_w=10.8, gap=2.7, stroke=0.21, align_left=5.0),
        ),
        # 0xFF002014: 60x30 playback wide-bar badge (matches FC 0xFF00200b footprint)
        "pb_60x30": (
            60, 30,
            make_cartridge_badge_gvff(60, 30, 12.0, -2.0, 48.0, -28.0, stroke_w=0.75),
        ),
        # 0xFF002015: 350x68 title banner
        "banner_350x68": (
            350, 68,
            make_hs_banner_350x68_gvff(),
        ),
        # 0xFF002016: 160x160 film simulation preview card
        "card_160x160": (
            160, 160,
            make_hs_card_160x160_gvff(),
        ),
        # 0xFF002017: 60x30 page number "14" (for ACROS after HS takes page 13 = 0xFF00200f)
        "page14_60x30": (
            60, 30,
            make_text_banner_gvff(60, 30, "14", char_h=24.0, char_w=15.0, gap=2.5, stroke=0.26, align_left=2.0),
        ),
        # 0xFF002018: 50x48 RAW-conv / Custom badge (matches FC 0xFF002010: x=7..43, y=-9..-35)
        "raw_50x48": (
            50, 48,
            make_cartridge_badge_gvff(50, 48, 7.0, -9.0, 43.0, -35.0, stroke_w=0.75),
        ),
    }


def build_hs_sublcd_bitmap(fc_bitmap_280: bytes) -> bytes:
    """Build 54x40 1-bit MSB-first top sub-LCD bitmap for HS (280 bytes, stride 7).

    Preserves the exact outer Fujifilm cartridge silhouette from FC (0x046903c0) and carves
    crisp, pixel-aligned 'H' and 'S' letters matching RA/FC stroke width and vertical alignment.
    """
    assert len(fc_bitmap_280) == 280
    w, h, stride = 54, 40, 7
    grid = [
        [(fc_bitmap_280[y * stride + (x // 8)] >> (7 - (x % 8))) & 1 for x in range(w)]
        for y in range(h)
    ]

    # Step 1: Fill interior letter box (x=13..42, y=12..27) solid '1' to erase 'F'/'C'
    # while leaving the exact outer cartridge edge and film-roll notch pixels 100% untouched!
    for y in range(12, 28):
        for x in range(13, 41):
            # Stay strictly inside the cartridge silhouette (check if right side tapers near x=39..41)
            if y >= 22 and x >= 39:
                continue
            grid[y][x] = 1

    # Step 2: Carve crisp 'H' (x=14..24, y=12..27, 11x16, 3px stems, 3px crossbar)
    def carve_rect(x0: int, y0: int, x1: int, y1: int) -> None:
        for yy in range(y0, y1):
            for xx in range(x0, x1):
                grid[yy][xx] = 0

    # 'H': left stem x=14..17, right stem x=22..25, crossbar y=18..21
    carve_rect(14, 12, 17, 28)
    carve_rect(22, 12, 25, 28)
    carve_rect(17, 18, 22, 21)

    # 'S': x=28..38, y=12..28 (11x16, crisp rounded geometric sans-serif matching 'R'/'A'/'F'/'C')
    # Top bar: y=12..15, x=29..37
    carve_rect(29, 12, 37, 15)
    # Upper-left vertical: y=13..20, x=28..31
    carve_rect(28, 13, 31, 20)
    # Upper-right serif tip: y=13..16, x=35..38
    carve_rect(35, 13, 38, 16)
    # Middle bar: y=18..21, x=29..37
    carve_rect(29, 18, 37, 21)
    # Lower-right vertical: y=19..27, x=35..38
    carve_rect(35, 19, 38, 27)
    # Lower-left serif tip: y=24..27, x=28..31
    carve_rect(28, 24, 31, 27)
    # Bottom bar: y=25..28, x=29..37
    carve_rect(29, 25, 37, 28)

    # Repack MSB-first into 280 bytes
    out = bytearray(280)
    for y in range(h):
        for x in range(w):
            if grid[y][x]:
                out[y * stride + (x // 8)] |= 1 << (7 - (x % 8))
    return bytes(out)


def render_gvff_to_pil(blob: bytes, scale: float = 2.0):
    """Render a GVFF blob to a Pillow RGBA Image (for visual verification & tests)."""
    import numpy as np
    from PIL import Image, ImageDraw

    assert blob[:4] == b"GVFF"
    paths, paints = struct.unpack_from("<2I", blob, 20)
    wf, hf = struct.unpack_from("<2f", blob, 48)
    w, h = int(round(abs(wf))), int(round(abs(hf)))
    paint_list = []
    for i in range(paints):
        r, g, b, a = struct.unpack_from("<4f", blob, 56 + i * 36 + 8)
        paint_list.append(
            tuple(int(max(0.0, min(1.0, v)) * 255) for v in (r, g, b, a))
        )
    W, H = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    img = Image.new("RGBA", (W, H), (36, 36, 36, 255))
    draw = ImageDraw.Draw(img, "RGBA")
    off = 56 + paints * 36
    for _ in range(paths):
        mode = struct.unpack_from("<I", blob, off)[0]
        pidx = struct.unpack_from("<I", blob, off + 16)[0]
        stroke_w = struct.unpack_from("<f", blob, off + 36)[0]
        count, size = struct.unpack_from("<2I", blob, off + 44)
        cmds = blob[off + 52 : off + 52 + count]
        start = off + 56 + (count // 4) * 4
        coords = struct.unpack_from(f"<{size // 4}f", blob, start)
        off = start + size
        subpaths = []
        cur = []
        ci = 0
        cx, cy = 0.0, 0.0
        for cmd in cmds:
            op = cmd & 0xFE
            rel = cmd & 1
            if op == 0x00:
                if cur:
                    subpaths.append(cur)
                    cur = []
            elif op == 0x02:
                if cur:
                    subpaths.append(cur)
                dx, dy = coords[ci], coords[ci + 1]; ci += 2
                cx, cy = (cx + dx, cy + dy) if rel else (dx, dy)
                cur = [(cx, cy)]
            elif op == 0x04:
                dx, dy = coords[ci], coords[ci + 1]; ci += 2
                cx, cy = (cx + dx, cy + dy) if rel else (dx, dy)
                cur.append((cx, cy))
            elif op == 0x0A:
                x1, y1, x2, y2 = coords[ci:ci + 4]; ci += 4
                if rel:
                    x1, y1, x2, y2 = cx + x1, cy + y1, cx + x2, cy + y2
                x0, y0 = cx, cy
                for s in range(1, 7):
                    t = s / 6.0; mt = 1.0 - t
                    cur.append((mt**2 * x0 + 2 * mt * t * x1 + t**2 * x2,
                                mt**2 * y0 + 2 * mt * t * y1 + t**2 * y2))
                cx, cy = x2, y2
            elif op == 0x0C:
                x1, y1, x2, y2, x3, y3 = coords[ci:ci + 6]; ci += 6
                if rel:
                    x1, y1, x2, y2, x3, y3 = cx + x1, cy + y1, cx + x2, cy + y2, cx + x3, cy + y3
                x0, y0 = cx, cy
                for s in range(1, 9):
                    t = s / 8.0; mt = 1.0 - t
                    cur.append((mt**3 * x0 + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x3,
                                mt**3 * y0 + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y3))
                cx, cy = x3, y3
        if cur:
            subpaths.append(cur)
        col = paint_list[pidx]
        if mode == VG_MODE_FILL:
            acc = np.zeros((H, W), dtype=np.uint8)
            for sp in subpaths:
                if len(sp) >= 3:
                    m = Image.new("L", (W, H), 0)
                    pts = [(x * scale, -y * scale) for x, y in sp]
                    ImageDraw.Draw(m).polygon(pts, fill=1)
                    acc ^= np.array(m)
            layer = Image.new("RGBA", (W, H), col)
            img.paste(layer, (0, 0), Image.fromarray(acc * col[3]))
        elif mode == VG_MODE_STROKE:
            for sp in subpaths:
                if len(sp) >= 2:
                    pts = [(x * scale, -y * scale) for x, y in sp] + [
                        (sp[0][0] * scale, -sp[0][1] * scale)
                    ]
                    draw.line(pts, fill=col, width=max(1, int(round(stroke_w * scale))))
    return img


def render_sublcd_to_pil(bitmap_280: bytes, scale: int = 4):
    from PIL import Image

    w, h, stride = 54, 40, 7
    img = Image.new("RGB", (w, h), (22, 24, 28))
    px = img.load()
    for y in range(h):
        for x in range(w):
            bit = (bitmap_280[y * stride + (x // 8)] >> (7 - (x % 8))) & 1
            if bit:
                px[x, y] = (232, 238, 244)
    return img.resize((w * scale, h * scale), Image.NEAREST)


def build_lc_sublcd_bitmap(fc_bitmap_280: bytes) -> bytes:
    """Build 54x40 1-bit MSB-first top sub-LCD bitmap for LC Leica Oil (280 bytes, stride 7)."""
    assert len(fc_bitmap_280) == 280
    w, h, stride = 54, 40, 7
    grid = [
        [(fc_bitmap_280[y * stride + (x // 8)] >> (7 - (x % 8))) & 1 for x in range(w)]
        for y in range(h)
    ]
    for y in range(12, 28):
        for x in range(13, 41):
            if y >= 22 and x >= 39:
                continue
            grid[y][x] = 1

    def carve_rect(x0: int, y0: int, x1: int, y1: int) -> None:
        for yy in range(y0, y1):
            for xx in range(x0, x1):
                grid[yy][xx] = 0

    # 'L': x=14..24, y=12..28
    carve_rect(14, 12, 17, 28)
    carve_rect(14, 25, 24, 28)

    # 'C': x=28..38, y=12..28 (crisp chamfered sans-serif matching H/S/F/C)
    carve_rect(29, 12, 37, 15)
    carve_rect(28, 13, 31, 27)
    carve_rect(29, 25, 37, 28)
    carve_rect(35, 13, 38, 17)
    carve_rect(35, 23, 38, 27)

    out = bytearray(280)
    for y in range(h):
        for x in range(w):
            if grid[y][x]:
                out[y * stride + (x // 8)] |= 1 << (7 - (x % 8))
    return bytes(out)


def save_hs_lc_artwork_preview(fc_bitmap_280: bytes, out_path: Path) -> None:
    """Save visual preview sheet of all 8 HS + 8 LC GVFF icons and HS/LC/FC top sub-LCD bitmaps."""
    from PIL import Image, ImageDraw

    hs_assets = build_all_hs_gvff()
    lc_assets = build_all_lc_gvff()
    hs_sub = build_hs_sublcd_bitmap(fc_bitmap_280)
    lc_sub = build_lc_sublcd_bitmap(fc_bitmap_280)

    sheet = Image.new("RGB", (1320, 1280), (18, 20, 24))
    dr = ImageDraw.Draw(sheet)

    def draw_section(title_txt: str, accent, assets, y_start: int, order):
        dr.text((24, y_start), title_txt, fill=accent)
        x, y, row_h = 24, y_start + 32, 0
        for key, label, sc in order:
            _, _, blob = assets[key]
            im = render_gvff_to_pil(blob, scale=sc).convert("RGB")
            if x + im.width + 24 > sheet.width:
                x = 24
                y += row_h + 40
                row_h = 0
            dr.text((x, y), label, fill=(215, 220, 226))
            sheet.paste(im, (x, y + 18))
            x += max(im.width, 195) + 26
            row_h = max(row_h, im.height + 22)
        return y + row_h + 36

    draw_section(
        "HS (HASSELBLAD HNCS Pure)  GVFF 0xFF002011..0xFF002018",
        (242, 101, 34),
        hs_assets,
        14,
        [
            ("small_36x36", "0x2011  36x36 HS", 2.5),
            ("quick_80x48", "0x2012  80x48 Q", 2.0),
            ("bkt_150x42", "0x2013  BKT", 2.0),
            ("pb_60x30", "0x2014  PB", 2.5),
            ("raw_50x48", "0x2018  RAW", 2.2),
            ("page14_60x30", "0x2017  Pg14", 2.5),
            ("banner_350x68", "0x2015  Banner", 1.5),
            ("card_160x160", "0x2016  Card", 1.8),
        ],
    )
    draw_section(
        "LC (LEICA OIL)  GVFF 0xFF002019..0xFF002020",
        (218, 42, 48),
        lc_assets,
        560,
        [
            ("small_36x36", "0x2019  36x36 LC", 2.5),
            ("quick_80x48", "0x201A  80x48 Q", 2.0),
            ("bkt_150x42", "0x201B  BKT", 2.0),
            ("pb_60x30", "0x201C  PB", 2.5),
            ("raw_50x48", "0x2020  RAW", 2.2),
            ("page15_60x30", "0x201F  Pg15", 2.5),
            ("banner_350x68", "0x201D  Banner", 1.5),
            ("card_160x160", "0x201E  Card", 1.8),
        ],
    )

    sub_y = 1040
    dr.text((24, sub_y), "Top Sub-LCD 54x40 Bitmaps:  FC (0x158D)  |  HS (0x158E)  |  LC (0x158F)", fill=(220, 224, 232))
    for i, (lbl, bmp) in enumerate([
        ("FC (0x158D)", fc_bitmap_280),
        ("HS (0x158E)", hs_sub),
        ("LC (0x158F)", lc_sub),
    ]):
        sx = 24 + i * 260
        dr.text((sx, sub_y + 26), lbl, fill=(190, 196, 206))
        sheet.paste(render_sublcd_to_pil(bmp, scale=4), (sx, sub_y + 46))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)


def save_artwork_preview(fc_bitmap_280: bytes, out_path: Path) -> None:
    """Save a clean visual preview sheet of all 8 HS GVFF icons + HS vs FC top sub-LCD icons."""
    from PIL import Image, ImageDraw

    assets = build_all_hs_gvff()
    hs_sub = build_hs_sublcd_bitmap(fc_bitmap_280)

    sheet = Image.new("RGB", (1120, 880), (18, 20, 24))
    dr = ImageDraw.Draw(sheet)
    dr.text((24, 14), "GFX100S V34+HS  Native Vector Icons (GVFF 0xFF002011..0xFF002018) & Top Sub-LCD (0x158E)", fill=(242, 101, 34))

    order = [
        ("small_36x36", "0xFF002011  36x36 Badge", 2.5),
        ("quick_80x48", "0xFF002012  80x48 Q-Menu", 2.0),
        ("bkt_150x42", "0xFF002013  150x42 Bracket", 2.0),
        ("pb_60x30", "0xFF002014  60x30 Playback", 2.5),
        ("raw_50x48", "0xFF002018  50x48 RAW-Conv", 2.2),
        ("page14_60x30", "0xFF002017  60x30 Page 14", 2.5),
        ("banner_350x68", "0xFF002015  350x68 Banner", 1.5),
        ("card_160x160", "0xFF002016  160x160 Menu Card", 2.0),
    ]
    x, y, row_h = 24, 48, 0
    for key, title, sc in order:
        _, _, blob = assets[key]
        im = render_gvff_to_pil(blob, scale=sc).convert("RGB")
        if x + im.width + 24 > sheet.width:
            x = 24
            y += row_h + 44
            row_h = 0
        dr.text((x, y), title, fill=(215, 220, 226))
        sheet.paste(im, (x, y + 18))
        x += max(im.width, 195) + 28
        row_h = max(row_h, im.height + 24)

    # Top Sub-LCD comparison right of the 160x160 card
    sub_x, sub_y = 400, 390
    dr.text((sub_x, sub_y), "Top Sub-LCD 54x40  HS (0x158E)  vs  FC (0x158D)", fill=(242, 101, 34))
    dr.text((sub_x, sub_y + 24), "HS (New 0x158E)", fill=(220, 224, 230))
    sheet.paste(render_sublcd_to_pil(hs_sub, scale=4), (sub_x, sub_y + 44))
    dr.text((sub_x + 250, sub_y + 24), "FC (Ref 0x158D)", fill=(160, 165, 175))
    sheet.paste(render_sublcd_to_pil(fc_bitmap_280, scale=4), (sub_x + 250, sub_y + 44))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
