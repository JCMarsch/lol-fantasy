"""Is this file really a picture, and what of it do we keep?

    clean(data)     -> (the file to store, its ending "png", "jpg" or "webp"), or a PictureError with a sentence

What somebody uploads is shown to other people, so nothing is taken from the name of the file. The first bytes say
what it is, the size comes from its own header, and only the parts that a browser needs to draw it are kept. So
where and when a photo was taken, notes, other pictures hidden in it and whatever hangs behind its end are all gone.
An SVG is never taken: it is a small web page and could have a script in it.

The page makes a picture small before it sends it. This here is for everything that comes in some other way.
"""

import struct
import zlib

MOST_BYTES = 200 * 1024                                  # the same number stands in database/schema.sql
MOST_PIXELS = 1024                                       # on each side

KINDS = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}

BROKEN = "This picture is broken, or only a part of it arrived. Try another file."
MOVES = "This picture moves. Choose one that stands still."


class PictureError(Exception):
    """str(error) is a sentence for the person who uploaded it."""


def clean(data):
    if not data:
        raise PictureError("Choose a picture first.")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        read, ending = _png, "png"
    elif data.startswith(b"\xff\xd8\xff"):
        read, ending = _jpeg, "jpg"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        read, ending = _webp, "webp"
    else:
        raise PictureError("This is not a picture that works here. Choose a PNG, a JPEG or a WebP.")
    if len(data) > MOST_BYTES:
        raise PictureError(f"The picture has {len(data) // 1024 + 1} KB, and {MOST_BYTES // 1024} KB is the most.")
    try:
        kept = read(data)
    except (struct.error, IndexError, zlib.error):       # it ended in the middle of something
        raise PictureError(BROKEN) from None
    if len(kept) > MOST_BYTES:                           # not possible, since parts are only left out
        raise PictureError(BROKEN)
    return kept, ending


def _check_size(width, height):
    if not width or not height:
        raise PictureError(BROKEN)
    if width > MOST_PIXELS or height > MOST_PIXELS:
        raise PictureError(f"The picture is {width} by {height} pixels, and {MOST_PIXELS} by {MOST_PIXELS} is the most.")


# ── PNG ──────────────────────────────────────────────────────────────────────
# A row of parts: how long it is, four letters for what it is, what is in it, and a check sum.

PNG_PARTS = {b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND", b"sRGB", b"gAMA", b"cHRM"}     # the last three are about colour
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}                # grey, colours, from a list, grey and clear, colours and clear


def _png(data):
    kept, pixels, place, needed = [data[:8]], [], 8, None
    while True:
        length, kind = struct.unpack(">I4s", data[place:place + 8])
        end = place + 12 + length
        if end > len(data) or struct.unpack(">I", data[end - 4:end])[0] != zlib.crc32(data[place + 4:end - 4]):
            raise PictureError(BROKEN)
        if (kind == b"IHDR") != (needed is None):        # it comes first, and once
            raise PictureError(BROKEN)
        if kind == b"IHDR":
            needed = _png_bytes(data[place + 8:end - 4])
        elif kind == b"acTL":
            raise PictureError(MOVES)
        elif kind == b"IDAT":
            pixels.append(data[place + 8:end - 4])
        if kind in PNG_PARTS:
            kept.append(data[place:end])
        elif kind[0] < ord("a"):                         # a capital letter first: cannot be drawn without it
            raise PictureError(BROKEN)
        if kind == b"IEND":
            break
        place = end

    # A small file can unpack to gigabytes. So unpack no more than such a picture has, and see that this is all of it.
    unpacker = zlib.decompressobj()
    unpacked = len(unpacker.decompress(b"".join(pixels), needed + 1))
    if unpacked != needed:
        raise PictureError(BROKEN)
    return b"".join(kept)


def _png_bytes(header):
    """How many bytes the pixels have when they are unpacked. Each line has one more in front."""
    width, height, depth, colours, packing, filtering, woven = struct.unpack(">IIBBBBB", header)
    _check_size(width, height)
    if colours not in CHANNELS or depth not in (1, 2, 4, 8, 16) or packing or filtering or woven > 1:
        raise PictureError(BROKEN)

    def lines(across, down):
        return down * (1 + (across * depth * CHANNELS[colours] + 7) // 8) if across and down else 0
    if not woven:
        return lines(width, height)
    # "Interlaced": seven coarser pictures one after another. (first column, first row, every how many of each)
    return sum(lines((width - x + step_x - 1) // step_x, (height - y + step_y - 1) // step_y)
               for x, y, step_x, step_y in ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)))


# ── JPEG ─────────────────────────────────────────────────────────────────────
# A row of parts too. Each begins with FF and a number. After the part "SOS" come the pixels, without a length.

SIZES = {0xC0, 0xC1, 0xC2}                               # the parts with the size, for the three kinds that browsers show
NEEDED = {0xC4, 0xDB, 0xDD, 0xEE}                        # tables, and Adobe's note on what the colours mean


def _jpeg(data):
    kept, place, sized, drawn = [data[:2]], 2, False, False
    while True:
        while data[place] == 0xFF and data[place + 1] == 0xFF:        # there may be some to fill up
            place += 1
        if data[place] != 0xFF:
            raise PictureError(BROKEN)
        kind = data[place + 1]
        if kind == 0xD9:                                 # the end. What comes behind it is not for us
            break
        length = struct.unpack(">H", data[place + 2:place + 4])[0]
        end = place + 2 + length
        if length < 2 or end > len(data):
            raise PictureError(BROKEN)
        if kind in SIZES:
            height, width = struct.unpack(">HH", data[place + 5:place + 9])
            _check_size(width, height)
            if sized:
                raise PictureError(BROKEN)
            sized = True
        elif 0xC0 <= kind <= 0xCF and kind != 0xC4:      # rare kinds that no browser shows
            raise PictureError("This kind of JPEG doesn't work in browsers. Save it again as an ordinary one.")
        if kind == 0xDA:                                 # the pixels, up to the next FF that is not one of theirs
            if not sized:
                raise PictureError(BROKEN)
            drawn = True
            while not (data[end] == 0xFF and data[end + 1] != 0 and not 0xD0 <= data[end + 1] <= 0xD7):
                end += 1
        if kind in SIZES or kind in NEEDED or kind == 0xDA:
            kept.append(data[place:end])
        place = end
    if not drawn:
        raise PictureError(BROKEN)
    return b"".join([*kept, b"\xff\xd9"])


# ── WebP ─────────────────────────────────────────────────────────────────────
# Parts again: four letters, how long, and what is in it, filled up to an even length.

HAS_CLEAR = 0x10                                         # of what the first part promises, all that we keep


def _webp(data):
    whole = struct.unpack("<I", data[4:8])[0] + 8
    if whole > len(data) or whole < 20:
        raise PictureError(BROKEN)
    kept, place, frame, drawn = [], 12, None, False
    while place < whole:
        kind, length = struct.unpack("<4sI", data[place:place + 8])
        inside = data[place + 8:place + 8 + length]
        if len(inside) != length or place + 8 + length > whole:
            raise PictureError(BROKEN)
        if kind == b"VP8X":
            if inside[0] & 0x02:
                raise PictureError(MOVES)
            frame = (int.from_bytes(inside[4:7], "little") + 1, int.from_bytes(inside[7:10], "little") + 1)
            _check_size(*frame)
            inside = bytes([inside[0] & HAS_CLEAR, 0, 0, 0]) + inside[4:10]
        elif kind in (b"ANIM", b"ANMF"):
            raise PictureError(MOVES)
        elif kind in (b"VP8 ", b"VP8L"):
            size = _webp_size(kind, inside)
            _check_size(*size)
            if drawn or (frame and frame != size):       # the outer size is not to be trusted
                raise PictureError(BROKEN)
            drawn = True
        if kind in (b"VP8X", b"ALPH", b"VP8 ", b"VP8L"):
            kept.append(kind + struct.pack("<I", len(inside)) + inside + b"\0" * (len(inside) % 2))
        place += 8 + length + length % 2
    if not drawn:
        raise PictureError(BROKEN)
    body = b"WEBP" + b"".join(kept)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _webp_size(kind, inside):
    if kind == b"VP8L":
        if inside[0] != 0x2F:
            raise PictureError(BROKEN)
        bits = struct.unpack("<I", inside[1:5])[0]
        return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
    if inside[3:6] != b"\x9d\x01\x2a":
        raise PictureError(BROKEN)
    width, height = struct.unpack("<HH", inside[6:10])
    return width & 0x3FFF, height & 0x3FFF
