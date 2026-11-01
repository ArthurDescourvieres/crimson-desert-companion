"""Read-only access to the game's PAZ archives (never writes to the game folder)."""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

import lz4.block
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

M32 = 0xFFFFFFFF
HASH_INIT = 0x000C5EDE
KEY_XOR = 0x60616263
KEY_DELTAS = (0, 0x0A0A0A0A, 0x0C0C0C0C, 0x06060606, 0x0E0E0E0E, 0x0A0A0A0A, 0x06060606, 0x02020202)


def _rot(x: int, k: int) -> int:
    return ((x << k) | (x >> (32 - k))) & M32


def lookup3(data: bytes, initval: int) -> int:
    """Bob Jenkins' lookup3 hashlittle."""
    a = b = c = (0xDEADBEEF + len(data) + initval) & M32
    pos, left = 0, len(data)
    while left > 12:
        x, y, z = struct.unpack_from("<III", data, pos)
        a = (a + x) & M32
        b = (b + y) & M32
        c = (c + z) & M32
        a = (a - c) & M32; a ^= _rot(c, 4); c = (c + b) & M32
        b = (b - a) & M32; b ^= _rot(a, 6); a = (a + c) & M32
        c = (c - b) & M32; c ^= _rot(b, 8); b = (b + a) & M32
        a = (a - c) & M32; a ^= _rot(c, 16); c = (c + b) & M32
        b = (b - a) & M32; b ^= _rot(a, 19); a = (a + c) & M32
        c = (c - b) & M32; c ^= _rot(b, 4); b = (b + a) & M32
        pos += 12
        left -= 12
    if left == 0:
        return c
    x, y, z = struct.unpack("<III", data[pos:].ljust(12, b"\0"))
    a = (a + x) & M32
    b = (b + y) & M32
    c = (c + z) & M32
    c ^= b; c = (c - _rot(b, 14)) & M32
    a ^= c; a = (a - _rot(c, 11)) & M32
    b ^= a; b = (b - _rot(a, 25)) & M32
    c ^= b; c = (c - _rot(b, 16)) & M32
    a ^= c; a = (a - _rot(c, 4)) & M32
    b ^= a; b = (b - _rot(a, 14)) & M32
    c ^= b; c = (c - _rot(b, 24)) & M32
    return c


def chacha_for(basename: str, data: bytes) -> bytes:
    seed = lookup3(basename.lower().encode(), HASH_INIT)
    nonce = struct.pack("<I", seed) * 4
    base = seed ^ KEY_XOR
    key = b"".join(struct.pack("<I", base ^ d) for d in KEY_DELTAS)
    enc = Cipher(algorithms.ChaCha20(key, nonce), mode=None).encryptor()
    return enc.update(data) + enc.finalize()


@dataclass
class Entry:
    path: str
    group: str
    paz: int
    offset: int
    comp_size: int
    orig_size: int
    flags: int

    @property
    def basename(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def compression(self) -> int:
        return (self.flags >> 16) & 0x0F

    @property
    def crypto(self) -> int:
        return (self.flags >> 20) & 0x0F


def _varint(data: bytes, off: int) -> tuple[int, int]:
    value, shift = 0, 0
    while True:
        byte = data[off]
        off += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, off
        shift += 7


def _read_names(data: bytes, off: int) -> tuple[dict[int, str], int]:
    """Front-coded name table: each name extends the entry `back` bytes earlier (0 = root)."""
    size = struct.unpack_from("<I", data, off)[0]
    start = off + 4
    end = start + size
    names: dict[int, str] = {}
    cur = start
    while cur < end:
        rel = cur - start
        back, cur = _varint(data, cur)
        length = data[cur]
        cur += 1
        names[rel] = (names[rel - back] if back else "") + data[cur:cur + length].decode("utf-8", "replace")
        cur += length
    if cur != end:
        raise ValueError(f"Table de noms incoherente: fin {cur} au lieu de {end}")
    return names, end


def read_index(group_dir: Path) -> list[Entry]:
    data = (group_dir / "0.pamt").read_bytes()
    paz_count = struct.unpack_from("<I", data, 4)[0]
    off = 16 + paz_count * 8 + max(paz_count - 1, 0) * 4

    folders, off = _read_names(data, off)
    nodes, off = _read_names(data, off)

    folder_count = struct.unpack_from("<I", data, off)[0]
    off += 4
    ranges = [struct.unpack_from("<4I", data, off + i * 16) for i in range(folder_count)]
    off += folder_count * 16
    file_count = struct.unpack_from("<I", data, off)[0]
    off += 4

    # File extensions live in a NUL-separated table after the records; flag byte 3 indexes it.
    ext_off = off + file_count * 20
    ext_size = struct.unpack_from("<I", data, ext_off)[0]
    extensions = data[ext_off + 4:ext_off + 4 + ext_size].decode("utf-8", "replace").split("\0")

    entries = []
    for _, folder_off, first, count in ranges:
        folder = folders.get(folder_off, "")
        for i in range(first, first + count):
            if i >= file_count:
                raise ValueError(f"Index de fichier {i} hors limites ({file_count})")
            ref, paz_off, comp, orig, flags = struct.unpack_from("<5I", data, off + i * 20)
            path = f"{folder}/{nodes[ref]}{extensions[flags >> 24]}"
            entries.append(Entry(path, group_dir.name, flags & 0xFF, paz_off, comp, orig, flags))
    return entries


def read_file(game_dir: Path, entry: Entry) -> bytes:
    with open(game_dir / entry.group / f"{entry.paz}.paz", "rb") as f:
        f.seek(entry.offset)
        blob = f.read(entry.comp_size)
    if entry.crypto:
        blob = chacha_for(entry.basename, blob)
    if entry.compression == 2:
        blob = lz4.block.decompress(blob, uncompressed_size=entry.orig_size)
    elif entry.compression != 0:
        raise ValueError(f"Compression {entry.compression} non geree pour {entry.path}")
    return blob
