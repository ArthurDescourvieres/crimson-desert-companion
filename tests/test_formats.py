import hashlib
import hmac
import struct
import unittest

import lz4.block
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

from companion import gamedata, paz, progress, save


class Lookup3(unittest.TestCase):
    def test_reference_vectors(self):
        text = b"Four score and seven years ago"
        self.assertEqual(paz.lookup3(text, 0), 0x17770551)
        self.assertEqual(paz.lookup3(text, 1), 0xCD628161)
        self.assertEqual(paz.lookup3(b"", 0), 0xDEADBEEF)


class NameTable(unittest.TestCase):
    def test_front_coded_names(self):
        entries = bytes([0, 8]) + b"gamedata" + bytes([10, 1]) + b"/" + bytes([3, 3]) + b"bin"
        names, end = paz._read_names(struct.pack("<I", len(entries)) + entries, 0)
        self.assertEqual(names[13], "gamedata/bin")
        self.assertEqual(end, 4 + len(entries))


class Paloc(unittest.TestCase):
    def test_parse(self):
        raw = b""
        for key, value in ((b"1234567890123456", "Bonjour é".encode()), (b"1234567890123457", b"Salut")):
            raw += struct.pack("<QI", len(key), len(key)) + key + struct.pack("<I", len(value)) + value
        compressed = lz4.block.compress(raw, store_size=False)
        head = b"paloc\0\0\0\0" + struct.pack("<II", len(compressed), len(raw))
        strings = gamedata.parse_paloc(head.ljust(512, b"\0") + compressed)
        self.assertEqual(strings["1234567890123456"], "Bonjour é")
        self.assertEqual(strings["1234567890123457"], "Salut")

    def test_clean_markup(self):
        self.assertEqual(gamedata.clean_text("{StaticInfo:Knowledge:X#Root's End}"), "Root's End")


class Decrypt(unittest.TestCase):
    def _container(self, plain: bytes) -> bytearray:
        key = save._key(2)
        compressed = lz4.block.compress(plain, store_size=False)
        nonce = bytes(range(16))
        cipher = Cipher(algorithms.ChaCha20(key, nonce), mode=None).encryptor()
        blob = bytearray(0x80)
        blob[:4] = b"SAVE"
        struct.pack_into("<H", blob, 4, 2)
        struct.pack_into("<II", blob, 0x12, len(plain), len(compressed))
        blob[0x1A:0x2A] = nonce
        blob[0x2A:0x4A] = hmac.new(key, compressed, hashlib.sha256).digest()
        return blob + cipher.update(compressed) + cipher.finalize()

    def test_round_trip(self):
        plain = b"donnees de test " * 40
        self.assertEqual(save.decrypt(bytes(self._container(plain))), plain)

    def test_rejects_tampering(self):
        blob = self._container(b"donnees de test " * 40)
        blob[-1] ^= 0xFF
        with self.assertRaises(save.SaveFormatError):
            save.decrypt(bytes(blob))

    def test_rejects_unknown_magic(self):
        with self.assertRaises(save.SaveFormatError):
            save.decrypt(b"NOPE" + bytes(200))


class FakeSave:
    def __init__(self, quests, missions):
        self.states = {"QuestStateData": quests, "MissionStateData": missions}

    def block(self, name):
        return name

    def elements(self, block, type_name):
        return iter(self.states[type_name])


class Spoilers(unittest.TestCase):
    data = {
        "quests": {
            1: {"name": "Quest_Done", "title": {"fr": "Faite", "en": "Done"}, "category": "main", "group": 1,
                "order": 1, "missions": [10]},
            2: {"name": "Quest_Current", "title": {"fr": "En cours", "en": "Current"}, "category": "main", "group": 1,
                "order": 2, "missions": [20, 21]},
            3: {"name": "Quest_Future", "title": {"fr": "Le secret final", "en": "Final secret"}, "category": "main",
                "group": 2, "order": 3, "missions": [30]},
        },
        "missions": {
            10: {"name": "Mission_Done", "order": 1, "title": {"fr": "A", "en": "A"}},
            20: {"name": "Mission_Current_Done", "order": 2, "title": {"fr": "B", "en": "B"}},
            21: {"name": "Mission_Current_Later", "order": 3, "title": {"fr": "Trahison", "en": "Betrayal"}},
            30: {"name": "Mission_Future", "order": 4, "title": {"fr": "C", "en": "C"}},
        },
    }
    save = FakeSave(
        [{"_questKey": 1, "_state": 5, "_completedTime": 100}, {"_questKey": 2, "_state": 2}],
        [{"_key": 10, "_state": 5, "_completedTime": 90}, {"_key": 20, "_state": 5, "_completedTime": 110},
         {"_key": 21, "_state": 2}],
    )

    def test_future_quest_hidden(self):
        self.assertEqual(progress.lookup("secret", self.save, self.data), [])

    def test_future_quest_shown_on_request(self):
        self.assertEqual(len(progress.lookup("secret", self.save, self.data, spoilers=True)), 1)

    def test_unreached_mission_hidden_in_current_quest(self):
        result = progress.lookup("En cours", self.save, self.data)[0]
        self.assertEqual([m["key"] for m in result["missions"]], [20])
        self.assertEqual(result["hidden_missions"], 1)


if __name__ == "__main__":
    unittest.main()
