"""Minimal pure-Python ISO/IEC 18004 QR code encoder (Byte mode, ECC Level M, SVG & ANSI output).

Zero third-party dependencies so `hyprlink-desktop` stays lean while rendering crisp vector QR
codes inside Qt6/QML (`Image { source: "data:image/svg+xml;base64,..." }`) and terminal CLI.
Supports QR Versions 1..15 (up to 412 UTF-8 bytes at ECC Level M).
"""

from __future__ import annotations

import base64

# (version, total_data_codewords, ec_codewords_per_block, group1_blocks, group1_data, group2_blocks, group2_data)
# ISO/IEC 18004 Table 9 — Error Correction Level M
_ECC_M_TABLE: list[tuple[int, int, int, int, int, int, int]] = [
    (1, 16, 10, 1, 16, 0, 0),
    (2, 28, 16, 1, 28, 0, 0),
    (3, 44, 26, 1, 44, 0, 0),
    (4, 64, 18, 2, 32, 0, 0),
    (5, 86, 24, 2, 43, 0, 0),
    (6, 108, 16, 4, 27, 0, 0),
    (7, 124, 18, 4, 31, 0, 0),
    (8, 154, 22, 2, 38, 2, 39),
    (9, 182, 22, 3, 36, 2, 37),
    (10, 216, 26, 4, 43, 1, 44),
    (11, 254, 30, 1, 50, 4, 51),
    (12, 290, 22, 6, 36, 2, 37),
    (13, 334, 22, 8, 37, 1, 38),
    (14, 365, 24, 4, 40, 5, 41),
    (15, 415, 24, 5, 41, 5, 42),
]

# Alignment pattern center coordinates per version (ISO/IEC 18004 Annex E)
_ALIGN_POS: dict[int, tuple[int, ...]] = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
    11: (6, 30, 54),
    12: (6, 32, 58),
    13: (6, 34, 62),
    14: (6, 26, 46, 66),
    15: (6, 26, 48, 70),
}

# Precomputed GF(256) exp/log tables with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], degree: int) -> list[int]:
    gen = _rs_generator(degree)
    res = list(data) + [0] * degree
    for i in range(len(data)):
        coef = res[i]
        if coef != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data) :]


def _select_version(byte_len: int) -> tuple[int, int, int, int, int, int, int]:
    for row in _ECC_M_TABLE:
        ver, total_dc = row[0], row[1]
        count_bits = 8 if ver <= 9 else 16
        needed_bits = 4 + count_bits + byte_len * 8
        if needed_bits <= total_dc * 8:
            return row
    raise ValueError(f"QR payload too large ({byte_len} bytes; max 412 bytes)")


def _encode_codewords(payload: bytes) -> tuple[int, list[int]]:
    ver, total_dc, ec_len, g1_b, g1_d, g2_b, g2_d = _select_version(len(payload))
    bits: list[int] = []

    def push(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode indicator
    push(len(payload), 8 if ver <= 9 else 16)
    for b in payload:
        push(b, 8)

    cap_bits = total_dc * 8
    term = min(4, cap_bits - len(bits))
    push(0, term)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw = [0] * (len(bits) // 8)
    for idx in range(len(data_cw)):
        val = 0
        for b in range(8):
            val = (val << 1) | bits[idx * 8 + b]
        data_cw[idx] = val

    pad_bytes = (0xEC, 0x11)
    pi = 0
    while len(data_cw) < total_dc:
        data_cw.append(pad_bytes[pi % 2])
        pi += 1

    # Split into blocks and compute Reed-Solomon EC codewords
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for count, length in ((g1_b, g1_d), (g2_b, g2_d)):
        for _ in range(count):
            blk = data_cw[pos : pos + length]
            pos += length
            blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, ec_len))

    # Interleave data codewords, then EC codewords
    out: list[int] = []
    max_d = max(len(b) for b in blocks)
    for i in range(max_d):
        for blk in blocks:
            if i < len(blk):
                out.append(blk[i])
    for i in range(ec_len):
        for eblk in ec_blocks:
            out.append(eblk[i])
    return ver, out


def _format_bits(mask: int) -> int:
    # ECC Level M indicator = 00
    data = (0b00 << 3) | (mask & 0b111)
    rem = data << 10
    for shift in range(14, 9, -1):
        if rem & (1 << shift):
            rem ^= 0x537 << (shift - 10)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(ver: int) -> int:
    rem = ver << 12
    for shift in range(17, 11, -1):
        if rem & (1 << shift):
            rem ^= 0x1F25 << (shift - 12)
    return (ver << 12) | rem


def _build_matrix(ver: int, codewords: list[int]) -> list[list[bool]]:
    size = ver * 4 + 17
    grid: list[list[bool]] = [[False] * size for _ in range(size)]
    func: list[list[bool]] = [[False] * size for _ in range(size)]

    def set_func(x: int, y: int, dark: bool) -> None:
        if 0 <= x < size and 0 <= y < size:
            grid[y][x] = dark
            func[y][x] = True

    def draw_finder(cx: int, cy: int) -> None:
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                dist = max(abs(dx), abs(dy))
                dark = dist != 2 and dist != 4
                set_func(cx + dx, cy + dy, dark)

    draw_finder(3, 3)
    draw_finder(size - 4, 3)
    draw_finder(3, size - 4)

    # Alignment patterns (must be placed BEFORE timing patterns so row/col 6 centers aren't skipped!)
    pos = _ALIGN_POS[ver]
    for cy in pos:
        for cx in pos:
            if (cx == pos[0] and cy == pos[0]) or (cx == pos[0] and cy == pos[-1]) or (cx == pos[-1] and cy == pos[0]):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    set_func(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)

    # Timing patterns
    for i in range(size):
        if not func[6][i]:
            set_func(i, 6, i % 2 == 0)
        if not func[i][6]:
            set_func(6, i, i % 2 == 0)

    # Reserve format info areas & dark module
    for i in range(9):
        if i != 6:
            set_func(8, i, False)
            set_func(i, 8, False)
    for i in range(8):
        set_func(size - 1 - i, 8, False)
        set_func(8, size - 1 - i, False)
    set_func(8, size - 8, True)  # Dark module

    # Version info for v >= 7
    if ver >= 7:
        vbits = _version_bits(ver)
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            a = size - 11 + (i % 3)
            b = i // 3
            set_func(a, b, bit)
            set_func(b, a, bit)

    # Place data bits in upward/downward zigzag columns
    bit_stream = [(cw >> s) & 1 for cw in codewords for s in range(7, -1, -1)]
    bi = 0
    upward = True
    x = size - 1
    while x > 0:
        if x == 6:
            x -= 1
        y_range = range(size - 1, -1, -1) if upward else range(size)
        for y in y_range:
            for dx in (0, -1):
                col = x + dx
                if not func[y][col]:
                    grid[y][col] = bool(bit_stream[bi]) if bi < len(bit_stream) else False
                    bi += 1
        upward = not upward
        x -= 2

    # Evaluate all 8 masks and choose lowest penalty
    best_mask = 0
    best_score = 10**9
    best_grid: list[list[bool]] = grid

    for mask in range(8):
        cand = [row[:] for row in grid]
        for y in range(size):
            for x in range(size):
                if func[y][x]:
                    continue
                invert = (
                    (x + y) % 2 == 0
                    if mask == 0
                    else y % 2 == 0
                    if mask == 1
                    else x % 3 == 0
                    if mask == 2
                    else (x + y) % 3 == 0
                    if mask == 3
                    else ((y // 2) + (x // 3)) % 2 == 0
                    if mask == 4
                    else ((x * y) % 2 + (x * y) % 3) == 0
                    if mask == 5
                    else (((x * y) % 2 + (x * y) % 3) % 2) == 0
                    if mask == 6
                    else (((x + y) % 2 + (x * y) % 3) % 2) == 0
                )
                if invert:
                    cand[y][x] = not cand[y][x]
        _apply_format(cand, mask)
        score = _penalty(cand)
        if score < best_score:
            best_score = score
            best_mask = mask
            best_grid = cand

    _apply_format(best_grid, best_mask)
    return best_grid


def _apply_format(mat: list[list[bool]], mask: int) -> None:
    size = len(mat)
    fbits = _format_bits(mask)
    for i in range(15):
        bit = bool((fbits >> i) & 1)
        if i < 6:
            mat[i][8] = bit
        elif i < 8:
            mat[i + 1][8] = bit
        else:
            mat[size - 15 + i][8] = bit

        if i < 8:
            mat[8][size - 1 - i] = bit
        elif i < 9:
            mat[8][15 - i] = bit
        else:
            mat[8][14 - i] = bit


def _penalty(mat: list[list[bool]]) -> int:
    size = len(mat)
    score = 0
    # Rule 1: runs of 5+ same color in rows and columns
    for y in range(size):
        run = 1
        for x in range(1, size):
            if mat[y][x] == mat[y][x - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for x in range(size):
        run = 1
        for y in range(1, size):
            if mat[y][x] == mat[y - 1][x]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    # Rule 2: 2x2 blocks of same color
    for y in range(size - 1):
        for x in range(size - 1):
            c = mat[y][x]
            if c == mat[y][x + 1] == mat[y + 1][x] == mat[y + 1][x + 1]:
                score += 3
    # Rule 4: dark/light balance
    dark = sum(1 for row in mat for cell in row if cell)
    pct = (dark * 100) // (size * size)
    score += (abs(pct - 50) // 5) * 10
    return score


def encode_matrix(text: str) -> list[list[bool]]:
    ver, codewords = _encode_codewords(text.encode("utf-8"))
    return _build_matrix(ver, codewords)


def to_svg(text: str, *, border: int = 3, fg: str = "#101216", bg: str = "#ffffff") -> str:
    mat = encode_matrix(text)
    size = len(mat)
    total = size + border * 2
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" shape-rendering="crispEdges">',
        f'<rect width="{total}" height="{total}" fill="{bg}"/>',
        f'<path fill="{fg}" d="',
    ]
    cmds: list[str] = []
    for y, row in enumerate(mat):
        x = 0
        while x < size:
            if row[x]:
                start = x
                while x < size and row[x]:
                    x += 1
                cmds.append(f"M{start + border},{y + border}h{x - start}v1h-{x - start}z")
            else:
                x += 1
    parts.append("".join(cmds))
    parts.append('"/></svg>')
    return "".join(parts)


def to_data_uri(text: str, *, border: int = 3, fg: str = "#101216", bg: str = "#ffffff") -> str:
    svg = to_svg(text, border=border, fg=fg, bg=bg).encode("utf-8")
    return "data:image/svg+xml;base64," + base64.b64encode(svg).decode("ascii")


def to_ascii(text: str, *, border: int = 2) -> str:
    mat = encode_matrix(text)
    size = len(mat)
    padded = [[False] * (size + border * 2) for _ in range(border)]
    for row in mat:
        padded.append([False] * border + row + [False] * border)
    padded.extend([[False] * (size + border * 2) for _ in range(border)])
    lines: list[str] = []
    for y in range(0, len(padded), 2):
        top = padded[y]
        bot = padded[y + 1] if y + 1 < len(padded) else [False] * len(top)
        line = "".join(
            "█" if (t and b) else "▀" if t else "▄" if b else " "
            for t, b in zip(top, bot)
        )
        lines.append(line)
    return "\n".join(lines)
