"""Turns the canvas into a PNG. A PNG this simple needs no image library."""

import struct
import zlib

PALETTE = [
    "#ffffff", "#c9ced6", "#7b8494", "#1d2433",
    "#f7a8c4", "#e5383b", "#f3831f", "#8a5a3b",
    "#ffd23f", "#a4de5c", "#2a9d4a", "#38c9c0",
    "#3aa0f2", "#2447c5", "#b56cf0", "#7a2a9c",
]


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def encode(pixels, size):
    """pixels is one colour number (0 to 15) per square, row by row."""
    if len(pixels) != size * size:
        raise ValueError("The canvas has the wrong number of squares")
    rows = b"".join(b"\0" + bytes(pixels[start:start + size]) for start in range(0, size * size, size))
    header = struct.pack(">IIBBBBB", size, size, 8, 3, 0, 0, 0)  # 8 bits per square, colours from a palette
    palette = b"".join(bytes.fromhex(colour[1:]) for colour in PALETTE)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"PLTE", palette)
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )
