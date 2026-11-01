"""Decrypt a save.save and read its self-describing schema. Never writes to the save."""
from __future__ import annotations

import hashlib
import hmac
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import lz4.block
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

_BASE = bytes.fromhex("C41B8E730DF259A637CC04E9B12F9668DA107A853E61F9224DB80AD75C13EF90")[:31]
_PREFIX = {1: b'^Qgbrm/.#@`zsr]\\@rvfal#"', 2: b"^Pearl--#Abyss__@!!"}
_SENTINEL = b"\xff" * 8
_SCALARS = {1: "<B", 2: "<H", 4: "<I", 8: "<Q"}


class SaveFormatError(ValueError):
    """The save does not match the format this reader understands."""


def _key(version: int) -> bytes:
    if version not in _PREFIX:
        raise SaveFormatError(f"Version de sauvegarde inconnue : {version}")
    material = _PREFIX[version] + b"PRIVATE_HMAC_SECRET_CHECK"
    return bytes(x ^ y for x, y in zip(_BASE, material)) + b"\x00"


def decrypt(blob: bytes) -> bytes:
    if blob[:4] != b"SAVE":
        raise SaveFormatError("Signature SAVE absente")
    version = struct.unpack_from("<H", blob, 4)[0]
    uncompressed, payload = struct.unpack_from("<II", blob, 0x12)
    if 0x80 + payload > len(blob):
        raise SaveFormatError("Sauvegarde tronquee")
    key = _key(version)
    cipher = Cipher(algorithms.ChaCha20(key, blob[0x1A:0x2A]), mode=None).encryptor()
    compressed = cipher.update(blob[0x80:0x80 + payload]) + cipher.finalize()
    if not hmac.compare_digest(hmac.new(key, compressed, hashlib.sha256).digest(), blob[0x2A:0x4A]):
        raise SaveFormatError("Controle HMAC invalide : format change ou fichier en cours d'ecriture")
    return lz4.block.decompress(compressed, uncompressed_size=uncompressed)


@dataclass
class Block:
    name: str
    offset: int
    size: int

    @property
    def end(self) -> int:
        return self.offset + self.size


class Save:
    def __init__(self, path: Path):
        self.path = path
        self.raw = decrypt(path.read_bytes())
        self.types, self.blocks = self._parse_schema()
        self.type_by_name = {t["name"]: t for t in self.types}

    def _u32(self, off: int) -> int:
        return struct.unpack_from("<I", self.raw, off)[0]

    def _text(self, off: int) -> tuple[str, int]:
        length = self._u32(off)
        return self.raw[off + 4:off + 4 + length].decode("ascii", "replace"), off + 4 + length

    def _parse_schema(self) -> tuple[list[dict], list[Block]]:
        raw = self.raw
        count = struct.unpack_from("<H", raw, 0x12)[0]
        name, pos = self._text(0x14)
        types = []
        for index in range(count):
            n_fields = struct.unpack_from("<H", raw, pos)[0]
            pos += 2
            fields = []
            for _ in range(n_fields):
                field_name, pos = self._text(pos)
                type_name, pos = self._text(pos)
                kind, size = struct.unpack_from("<HH", raw, pos)
                pos += 8
                fields.append({"name": field_name, "type": type_name, "kind": kind, "size": size})
            types.append({"index": index, "name": name, "fields": fields})
            if index != count - 1:
                name, pos = self._text(pos)
        blocks = []
        for i in range(self._u32(pos + 4)):
            cls, _, _, off, size = struct.unpack_from("<5I", raw, pos + 12 + i * 20)
            if cls >= count:
                raise SaveFormatError(f"Classe {cls} hors du schema")
            blocks.append(Block(types[cls]["name"], off, size))
        return types, blocks

    def block(self, name: str) -> Block:
        for block in self.blocks:
            if block.name == name:
                return block
        raise SaveFormatError(f"Bloc {name} absent de la sauvegarde")

    def walk(self, block: Block) -> Iterator[tuple[str, dict]]:
        """Yield (type name, leading fixed-size fields) for every inline element, in file order."""
        raw = self.raw
        pos = raw.find(_SENTINEL, block.offset, block.end)
        while pos != -1:
            if pos + 12 <= block.end and self._u32(pos + 8) == pos + 12:
                type_index = struct.unpack_from("<H", raw, pos - 3)[0]
                if type_index < len(self.types):
                    for n in range(1, 17):
                        head = pos - 5 - n
                        if head >= block.offset and struct.unpack_from("<H", raw, head)[0] == n:
                            type_def = self.types[type_index]
                            yield type_def["name"], self._leading_fields(type_def, raw[head + 2:head + 2 + n], pos + 16)
                            break
            pos = raw.find(_SENTINEL, pos + 1, block.end)

    def elements(self, block: Block, type_name: str) -> Iterator[dict]:
        """Yield the leading fixed-size fields of every inline list element of a type."""
        if type_name not in self.type_by_name:
            raise SaveFormatError(f"Type {type_name} absent du schema")
        return (fields for name, fields in self.walk(block) if name == type_name)

    def _leading_fields(self, type_def: dict, mask: bytes, cur: int) -> dict:
        out = {}
        for i, field in enumerate(type_def["fields"]):
            if i // 8 >= len(mask) or not mask[i // 8] >> (i % 8) & 1:
                continue
            if field["kind"] not in (0, 2) or field["size"] <= 0:
                break
            if field["size"] in _SCALARS:
                out[field["name"]] = struct.unpack_from(_SCALARS[field["size"]], self.raw, cur)[0]
            cur += field["size"]
        return out

    def trailing_fields(self, block: Block) -> dict:
        """Read the fixed-size fields stored at the very end of a top-level block."""
        raw = self.raw
        n = struct.unpack_from("<H", raw, block.offset)[0]
        mask = raw[block.offset + 2:block.offset + 2 + n]
        out, cur = {}, block.end
        for i in range(len(self.type_by_name[block.name]["fields"]) - 1, -1, -1):
            field = self.type_by_name[block.name]["fields"][i]
            if i // 8 >= len(mask) or not mask[i // 8] >> (i % 8) & 1:
                continue
            if field["kind"] not in (0, 2) or field["size"] <= 0:
                break
            cur -= field["size"]
            if field["size"] in _SCALARS:
                out[field["name"]] = struct.unpack_from(_SCALARS[field["size"]], raw, cur)[0]
        return out
