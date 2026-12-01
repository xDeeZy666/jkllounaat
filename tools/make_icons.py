"""Piirtää sovelluksen ikonit (lautanen oranssilla pohjalla) ilman ulkoisia kirjastoja."""

import struct
import zlib
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
BG = (232, 89, 12)
WHITE = (255, 255, 255)
RIM = (255, 214, 186)


def pixel(x: float, y: float, s: int):
    cx = cy = s / 2
    r = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5 / s
    if r < 0.20:
        return WHITE
    if r < 0.225:
        return RIM
    if r < 0.32:
        return WHITE
    return BG


def png(size: int) -> bytes:
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            # 2x2 supersampling pehmeämpiä reunoja varten
            acc = [0, 0, 0]
            for dx in (0.25, 0.75):
                for dy in (0.25, 0.75):
                    c = pixel(x + dx, y + dy, size)
                    acc = [a + b for a, b in zip(acc, c)]
            rows.extend(int(a / 4) for a in acc)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b"")


if __name__ == "__main__":
    for s in (192, 512):
        (SITE / f"icon-{s}.png").write_bytes(png(s))
    (SITE / "icon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<rect width="100" height="100" rx="22" fill="#e8590c"/>'
        '<circle cx="50" cy="50" r="32" fill="#fff"/>'
        '<circle cx="50" cy="50" r="21" fill="none" stroke="#ffd6ba" stroke-width="2.5"/></svg>\n',
        encoding="utf-8",
    )
    print("Ikonit tehty.")
